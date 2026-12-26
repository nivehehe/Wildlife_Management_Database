import os
import re
from datetime import date, datetime
from pathlib import Path
from calendar import monthrange

import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv

PROJECT_DIR = Path(__file__).resolve().parents[1]
load_dotenv(PROJECT_DIR / ".env")

DB_CONFIG = {
    "host": os.getenv("DB_HOST"),
    "port": os.getenv("DB_PORT"),
    "database": os.getenv("DB_NAME"),
    "user": os.getenv("DB_USER"),
    "password": os.getenv("DB_PASSWORD")
}

SPECIES = {
    "white stork": "White Stork",
    "lesser black-backed gull": "Lesser Black-backed Gull",
    "western marsh harrier": "Western Marsh Harrier"
}


VARIABLES = {
    "temperature": "temperature_c",
    "precipitation": "precipitation_mm",
    "wind speed": "wind_speed_ms",
    "ndvi": "ndvi",
    "evi": "evi"
}


# Additional names users may use for environmental variables.
VARIABLE_ALIASES = {
    "temperature": "temperature_c",
    "temperature_c": "temperature_c",
    "precipitation": "precipitation_mm",
    "precipitation_mm": "precipitation_mm",
    "rainfall": "precipitation_mm",
    "wind speed": "wind_speed_ms",
    "wind_speed": "wind_speed_ms",
    "wind_speed_ms": "wind_speed_ms",
    "ndvi": "ndvi",
    "evi": "evi"
}


MONTHS = {
    "january": 1,
    "february": 2,
    "march": 3,
    "april": 4,
    "may": 5,
    "june": 6,
    "july": 7,
    "august": 8,
    "september": 9,
    "october": 10,
    "november": 11,
    "december": 12
}


# Natural-language comparison operators mapped to SQL operators.
OPERATOR_ALIASES = {
    "above": ">",
    "exceeds": ">",
    "exceed": ">",
    "exceeded": ">",
    "greater than": ">",
    "more than": ">",
    "higher than": ">",
    ">": ">",

    "below": "<",
    "under": "<",
    "less than": "<",
    "lower than": "<",
    "<": "<",

    "at least": ">=",
    "greater than or equal to": ">=",
    "no less than": ">=",
    ">=": ">=",

    "at most": "<=",
    "less than or equal to": "<=",
    "no more than": "<=",
    "<=": "<=",

    "equal to": "=",
    "equals": "=",
    "equal": "=",
    "=": "="
}

_TOKEN_PATTERN = re.compile(
    r">=|<=|>|<|=|\(|\)|m/s|-?(?:\d+(?:\.\d*)?|\.\d+)|[A-Za-z_][A-Za-z0-9_-]*"
)


class _ConditionParser:
    """Parse environmental predicates with AND precedence over OR."""

    def __init__(self, expression):
        self.tokens = self._tokenize(expression)
        self.position = 0

    @staticmethod
    def _tokenize(expression):
        expression = expression.replace("°", " ")
        tokens = []
        position = 0

        for match in _TOKEN_PATTERN.finditer(expression):
            if expression[position:match.start()].strip():
                raise ValueError(
                    "The environmental condition contains unsupported characters."
                )
            tokens.append(match.group(0).lower())
            position = match.end()

        if expression[position:].strip():
            raise ValueError(
                "The environmental condition contains unsupported characters."
            )
        if not tokens:
            raise ValueError("Please provide an environmental condition after 'where'.")

        return tokens

    def _peek(self, offset=0):
        index = self.position + offset
        return self.tokens[index] if index < len(self.tokens) else None

    def _consume(self, expected=None):
        token = self._peek()
        if token is None:
            raise ValueError("The environmental condition is incomplete.")
        if expected is not None and token != expected:
            raise ValueError(f"Expected '{expected}' in the environmental condition.")
        self.position += 1
        return token

    def _match_phrase(self, phrases):
        for phrase in sorted(phrases, key=len, reverse=True):
            if phrase in {">", "<", ">=", "<=", "="}:
                if self._peek() == phrase:
                    self.position += 1
                    return phrase
                continue
            words = re.findall(r"[a-z0-9_]+", phrase.lower())
            if self.tokens[self.position:self.position + len(words)] == words:
                self.position += len(words)
                return phrase.lower()
        return None

    def _variable(self):
        alias = self._match_phrase(VARIABLE_ALIASES)
        if alias is None:
            token = self._peek()
            if token is None:
                raise ValueError("Please specify an environmental variable.")
            if token in {"and", "or", ")"}:
                raise ValueError("Expected an environmental variable.")
            raise ValueError(f"Unsupported environmental variable: '{token}'.")
        return VARIABLE_ALIASES[alias]

    def _number(self, description):
        token = self._peek()
        if token is None or not re.fullmatch(
            r"-?(?:\d+(?:\.\d*)?|\.\d+)", token
        ):
            raise ValueError(f"Please provide a numeric {description} value.")
        self.position += 1
        return float(token)

    def _consume_optional_unit(self, column):
        units = {
            "temperature_c": {"c"},
            "precipitation_mm": {"mm"},
            "wind_speed_ms": {"m/s"}
        }
        if self._peek() in units.get(column, set()):
            self._consume()

    def _condition(self):
        column = self._variable()

        if self._peek() == "is":
            self._consume("is")
        elif self._peek() == "was":
            self._consume("was")

        if self._peek() == "between":
            self._consume("between")
            lower = self._number("lower range")
            if self._peek() != "and":
                raise ValueError("A range condition must use 'and' between its values.")
            self._consume("and")
            upper = self._number("upper range")
            self._consume_optional_unit(column)
            if lower > upper:
                raise ValueError("The lower range value cannot exceed the upper value.")
            return {"kind": "range", "column": column,
                    "lower": lower, "upper": upper}

        negated = False
        if self._peek() == "not":
            self._consume("not")
            negated = True

        state = self._peek()
        if state in {"missing", "null", "available"}:
            self._consume()
            is_null = state in {"missing", "null"}
            if negated:
                is_null = not is_null
            return {"kind": "null", "column": column, "is_null": is_null}
        if negated:
            raise ValueError(
                "'not' is only supported with missing, null, or available predicates."
            )

        # Comparison operators have fixed, allowlisted SQL equivalents.
        operator_alias = self._match_phrase(OPERATOR_ALIASES)
        if operator_alias is None:
            if self._peek() is None:
                raise ValueError(
                    "Please provide a comparison operator and numeric value."
                )
            raise ValueError(
                f"Unsupported or incomplete condition near '{self._peek()}'."
            )
        value = self._number("threshold")
        self._consume_optional_unit(column)
        return {
            "kind": "comparison",
            "column": column,
            "operator": OPERATOR_ALIASES[operator_alias],
            "value": value
        }

    def _primary(self):
        if self._peek() == "(":
            self._consume("(")
            expression = self._or_expression()
            if self._peek() != ")":
                raise ValueError("The environmental condition has an unmatched '('.")
            self._consume(")")
            return expression
        if self._peek() == ")":
            raise ValueError("The environmental condition has an unmatched ')'.")
        return self._condition()

    def _and_expression(self):
        expression = self._primary()
        while self._peek() == "and":
            self._consume("and")
            expression = {
                "kind": "and",
                "left": expression,
                "right": self._primary()
            }
        return expression

    def _or_expression(self):
        expression = self._and_expression()
        while self._peek() == "or":
            self._consume("or")
            expression = {
                "kind": "or",
                "left": expression,
                "right": self._and_expression()
            }
        return expression

    def parse(self):
        expression = self._or_expression()
        if self._peek() is not None:
            if self._peek() == ")":
                raise ValueError("The environmental condition has an unmatched ')'.")
            raise ValueError(
                f"Unexpected '{self._peek()}' in the environmental condition."
            )
        return expression


def _extract_condition_text(question):
    where_match = re.search(r"\bwhere\b(?!\s+was\b)", question, re.IGNORECASE)
    if where_match:
        expression = question[where_match.end():]
    else:
        # Retain support for concise threshold questions without the word "where".
        if not re.search(
            r"\b(?:between|above|below|under|exceed(?:ed|s)?|greater|less|"
            r"higher|lower|at least|at most|missing|null|available)\b|>=|<=|[<>]",
            question,
            re.IGNORECASE
        ):
            return None
        variable_match = _find_variable_match(question)
        if variable_match is None:
            return None
        expression = question[variable_match.start():]

    month_names = "|".join(sorted(MONTHS, key=len, reverse=True))
    date_patterns = (
        rf"\b(?:during|in|for)\s+(?:{month_names})\s+\d{{4}}\b",
        rf"\b(?:on\s+)?\d{{1,2}}\s+(?:{month_names})\s+\d{{4}}\b"
    )
    for pattern in date_patterns:
        expression = re.sub(pattern, "", expression, flags=re.IGNORECASE)

    # A date qualifier between predicates can leave a repeated connector.
    expression = re.sub(
        r"\b(and|or)\b(?:\s+\1\b)+",
        r"\1",
        expression,
        flags=re.IGNORECASE
    )

    for species_name in sorted(SPECIES, key=len, reverse=True):
        species_pattern = rf"{re.escape(species_name)}"
        expression = re.sub(
            rf"\bfor\s+(?:the\s+)?{species_pattern}\b",
            "",
            expression,
            flags=re.IGNORECASE
        )
        expression = re.sub(
            rf"\b{species_pattern}\b",
            "",
            expression,
            flags=re.IGNORECASE
        )
    return expression.strip(" \t\r\n.,;!?")


def _find_variable_match(text):
    matches = []
    for alias in VARIABLE_ALIASES:
        match = re.search(
            rf"(?<!\w){re.escape(alias)}(?!\w)",
            text,
            re.IGNORECASE
        )
        if match:
            matches.append((match.start(), -len(alias), match))
    if not matches:
        return None
    return min(matches, key=lambda result: (result[0], result[1]))[2]


def _resolve_environmental_variable(text):
    match = _find_variable_match(text)
    if match is None:
        return None
    return VARIABLE_ALIASES[match.group(0).lower()]


def _compile_condition(expression):
    allowed_columns = set(VARIABLES.values())

    def compile_node(node):
        kind = node["kind"]
        if kind in {"and", "or"}:
            left_sql, left_params = compile_node(node["left"])
            right_sql, right_params = compile_node(node["right"])
            return (
                f"({left_sql} {kind.upper()} {right_sql})",
                left_params + right_params
            )

        column = node["column"]
        if column not in allowed_columns:
            raise ValueError("Unsupported environmental variable.")

        if kind == "range":
            return (
                f"m.{column} BETWEEN %s AND %s",
                [node["lower"], node["upper"]]
            )
        if kind == "null":
            operator = "IS NULL" if node["is_null"] else "IS NOT NULL"
            return f"m.{column} {operator}", []
        if kind == "comparison":
            operator = node["operator"]
            if operator not in {">", "<", ">=", "<=", "="}:
                raise ValueError("Unsupported comparison operator.")
            return f"m.{column} {operator} %s", [node["value"]]
        raise ValueError("Unsupported environmental condition.")

    return compile_node(expression)


def _flatten_condition(expression):
    if expression["kind"] in {"and", "or"}:
        return (
            _flatten_condition(expression["left"])
            + _flatten_condition(expression["right"])
        )
    if expression["kind"] == "comparison":
        return [{
            "variable": expression["column"],
            "operator": expression["operator"],
            "value": expression["value"]
        }]
    if expression["kind"] == "range":
        return [{
            "variable": expression["column"],
            "operator": "BETWEEN",
            "lower": expression["lower"],
            "upper": expression["upper"]
        }]
    return [{
        "variable": expression["column"],
        "operator": "IS NULL" if expression["is_null"] else "IS NOT NULL",
        "value": None
    }]


def extract_date_filter(question):

    # Example: on 15 June 2014
    single_date = re.search(
        r"\b(?:on\s+)?(\d{1,2})\s+"
        r"(january|february|march|april|may|june|"
        r"july|august|september|october|november|december)"
        r"\s+(\d{4})\b",
        question,
        re.IGNORECASE
    )

    if single_date:

        day = int(single_date.group(1))
        month = MONTHS[single_date.group(2).lower()]
        year = int(single_date.group(3))

        selected_date = date(year, month, day)

        return selected_date, selected_date

    # Example: during June 2014
    month_date = re.search(
        r"\b(?:during|in|for)\s+"
        r"(january|february|march|april|may|june|"
        r"july|august|september|october|november|december)"
        r"\s+(\d{4})\b",
        question,
        re.IGNORECASE
    )

    if month_date:

        month = MONTHS[month_date.group(1).lower()]
        year = int(month_date.group(2))

        start_date = date(year, month, 1)
        end_date = date(year, month, monthrange(year, month)[1])

        return start_date, end_date

    year_date = re.search(
        r"\b(?:during|in|for)\s+(\d{4})\b",
        question,
        re.IGNORECASE
    )

    if year_date:
        year = int(year_date.group(1))
        return date(year, 1, 1), date(year, 12, 31)

    return None, None


def extract_threshold_conditions(question):
    expression_text = _extract_condition_text(question)
    if expression_text is None:
        return []
    return _flatten_condition(_ConditionParser(expression_text).parse())


def interpret_question(question):

    text = question.lower().strip()

    if not text:
        raise ValueError("Please enter a question.")

    # Identify species.
    selected_species = None

    for name, official_name in SPECIES.items():
        if name in text:
            selected_species = official_name
            break

    # Resolve average and threshold variables through the same alias map.
    selected_variable = _resolve_environmental_variable(text)

    # Identify dates.
    start_date, end_date = extract_date_filter(text)

    # Parse threshold and missing-value predicates into a logical expression tree.
    condition_text = _extract_condition_text(question)
    condition_expression = (
        _ConditionParser(condition_text).parse()
        if condition_text is not None else None
    )
    threshold_conditions = (
        _flatten_condition(condition_expression)
        if condition_expression is not None else []
    )

    average_requested = any(
        word in text for word in ["average", "avg", "mean"]
    )
    cross_species_maximum = (
        "which species" in text
        and average_requested
        and re.search(
            r"\b(?:highest|maximum|max|greatest|largest)\b",
            text
        ) is not None
    )
    cross_species_comparison = (
        "compare" in text
        and average_requested
        and "species" in text
    )

    # Determine operation.
    if condition_expression is not None:

        operation = "threshold"

    elif cross_species_maximum:

        operation = "cross_species_max_average"

    elif cross_species_comparison:

        operation = "cross_species_average"

    elif average_requested:

        operation = "average"

    elif any(word in text for word in [
        "where", "location", "observations", "show", "find"
    ]):

        operation = "retrieve"

    else:
        raise ValueError(
            "I could not identify the requested operation."
        )

    if operation in {
        "threshold",
        "cross_species_max_average",
        "cross_species_average"
    }:

        if operation != "threshold" and not selected_variable:
            raise ValueError("Please specify an environmental variable.")

        return {
            "operation": operation,
            "species": selected_species,
            "variable": (
                selected_variable
                if operation in {
                    "cross_species_max_average",
                    "cross_species_average"
                }
                else (
                    threshold_conditions[0]["variable"]
                    if operation == "threshold"
                    and len(threshold_conditions) == 1
                    else None
                )
            ),
            "start_date": start_date,
            "end_date": end_date,
            "threshold_conditions": threshold_conditions,
            "condition_expression": condition_expression
        }

    # Existing retrieval and average requirements remain unchanged.
    if operation == "average" and not selected_variable:
        raise ValueError(
            "Please specify an environmental variable."
        )

    if not selected_species:
        raise ValueError(
            "Please specify one of the three supported bird species."
        )

    if operation == "average" and not start_date:
        raise ValueError(
            "Please specify a date or month and year."
        )

    return {
        "operation": operation,
        "species": selected_species,
        "variable": selected_variable,
        "start_date": start_date,
        "end_date": end_date,
        "threshold_conditions": [],
        "condition_expression": None
    }


def process_question(question):

    interpreted = interpret_question(question)

    connection = None
    cursor = None

    try:

        connection = psycopg2.connect(**DB_CONFIG)

        cursor = connection.cursor(
            cursor_factory=RealDictCursor
        )

        operation = interpreted["operation"]
        total_matches = None

        # --------------------------------------------------
        # RETRIEVAL QUERY
        # --------------------------------------------------

        if operation == "retrieve":

            where_conditions = ["s.common_name = %s"]
            params = [interpreted["species"]]

            if interpreted["start_date"] is not None:
                where_conditions.append(
                    "m.observation_date BETWEEN %s AND %s"
                )
                params.extend([
                    interpreted["start_date"],
                    interpreted["end_date"]
                ])

            where_clause = " AND ".join(where_conditions)
            limit_clause = (
                "LIMIT 200"
                if interpreted["start_date"] is not None
                else ""
            )

            count_sql = """
                SELECT COUNT(*) AS total_matches
                FROM migration_observations m
                JOIN species s ON m.species_id = s.species_id
                WHERE {where_clause}
            """.format(where_clause=where_clause)
            cursor.execute(count_sql, params)
            total_matches = cursor.fetchone()["total_matches"]

            sql = f"""
                SELECT
                    s.common_name,
                    s.scientific_name,
                    m.observation_date,
                    m.location_lat,
                    m.location_long,
                    ST_AsText(m.location) AS spatial_location,
                    m.observation_count,
                    m.temperature_c,
                    m.precipitation_mm,
                    m.wind_speed_ms,
                    m.ndvi,
                    m.evi

                FROM migration_observations m

                JOIN species s
                    ON m.species_id = s.species_id

                WHERE {where_clause}

                ORDER BY m.observation_date
                {limit_clause}
            """

        # --------------------------------------------------
        # AVERAGE QUERY
        # --------------------------------------------------

        elif operation == "average":

            # Column is selected only from the approved allowlist.
            variable = interpreted["variable"]

            sql = f"""
                SELECT
                    s.common_name,

                    AVG(m.{variable}) AS average_value,

                    COUNT(m.{variable}) AS valid_records,

                    COUNT(*) - COUNT(m.{variable})
                        AS missing_records,

                    COUNT(*) AS total_records

                FROM migration_observations m

                JOIN species s
                    ON m.species_id = s.species_id

                WHERE s.common_name = %s
                  AND m.observation_date
                      BETWEEN %s AND %s

                GROUP BY s.common_name
            """

            params = (
                interpreted["species"],
                interpreted["start_date"],
                interpreted["end_date"]
            )

        # --------------------------------------------------
        # CROSS-SPECIES AVERAGE COMPARISONS
        # --------------------------------------------------

        elif operation in {
            "cross_species_max_average",
            "cross_species_average"
        }:

            variable = interpreted["variable"]
            if variable not in set(VARIABLES.values()):
                raise ValueError("Unsupported environmental variable.")

            where_conditions = []
            params = []

            if interpreted["start_date"] is not None:
                where_conditions.append(
                    "m.observation_date BETWEEN %s AND %s"
                )
                params.extend([
                    interpreted["start_date"],
                    interpreted["end_date"]
                ])

            where_clause = (
                "WHERE " + " AND ".join(where_conditions)
                if where_conditions else ""
            )
            order_by = (
                "average_value DESC NULLS LAST, s.common_name"
                if operation == "cross_species_max_average"
                else "s.common_name"
            )

            sql = f"""
                SELECT
                    s.common_name,
                    AVG(m.{variable}) AS average_value,
                    COUNT(m.{variable}) AS valid_records,
                    COUNT(*) - COUNT(m.{variable}) AS missing_records,
                    COUNT(*) AS total_records
                FROM migration_observations m
                JOIN species s ON m.species_id = s.species_id
                {where_clause}
                GROUP BY s.species_id, s.common_name
                ORDER BY {order_by}
            """

        # --------------------------------------------------
        # ENVIRONMENTAL THRESHOLD QUERY
        # --------------------------------------------------

        elif operation == "threshold":

            where_conditions = []
            params = []

            # Optional species filter.
            if interpreted["species"]:

                where_conditions.append(
                    "s.common_name = %s"
                )

                params.append(interpreted["species"])

            # Optional date filter.
            if interpreted["start_date"]:

                where_conditions.append(
                    "m.observation_date BETWEEN %s AND %s"
                )

                params.extend([
                    interpreted["start_date"],
                    interpreted["end_date"]
                ])

            condition_sql, condition_params = _compile_condition(
                interpreted["condition_expression"]
            )
            where_conditions.append(condition_sql)
            params.extend(condition_params)

            where_clause = " AND ".join(where_conditions)

            count_sql = f"""
                SELECT COUNT(*) AS total_matches
                FROM migration_observations m
                JOIN species s ON m.species_id = s.species_id
                WHERE {where_clause}
            """
            cursor.execute(count_sql, params)
            total_matches = cursor.fetchone()["total_matches"]

            sql = f"""
                SELECT
                    s.common_name,
                    s.scientific_name,
                    m.observation_date,
                    m.location_lat,
                    m.location_long,
                    ST_AsText(m.location) AS spatial_location,
                    m.observation_count,
                    m.temperature_c,
                    m.precipitation_mm,
                    m.wind_speed_ms,
                    m.ndvi,
                    m.evi

                FROM migration_observations m

                JOIN species s
                    ON m.species_id = s.species_id

                WHERE {where_clause}

                ORDER BY m.observation_date
                LIMIT 200
            """

        else:

            raise ValueError("Unsupported query operation.")

        cursor.execute(sql, params)

        records = cursor.fetchall()

        if operation == "average":
            total_matches = (
                records[0]["total_records"] if records else 0
            )
        elif operation in {
            "cross_species_max_average",
            "cross_species_average"
        }:
            total_matches = sum(
                record["total_records"] for record in records
            )

        # Convert dates into JSON-compatible strings.
        for record in records:

            for key, value in record.items():

                if isinstance(value, (date, datetime)):
                    record[key] = value.isoformat()

        # Convert interpreted dates for the JSON response.
        interpreted_response = {}

        for key, value in interpreted.items():
            if isinstance(value, (date, datetime)):
                interpreted_response[key] = value.isoformat()

            else:
                interpreted_response[key] = value

        response = {
            "status": "success",
            "original_question": question,
            "interpreted_filters": interpreted_response,
            "records": records,
            # This is the returned-row count; SELECT queries may be capped at 200.
            "record_count": len(records),
            "total_matches": total_matches,
            "returned_records": len(records)
        }

        if operation == "cross_species_max_average":
            winner = next(
                (
                    record for record in records
                    if record["average_value"] is not None
                ),
                None
            )
            response["highest_average"] = (
                {
                    "species": winner["common_name"],
                    "average_value": winner["average_value"]
                }
                if winner else None
            )

        return response

    finally:
        try:
            if cursor:
                cursor.close()
        finally:
            if connection:
                connection.close()


if __name__ == "__main__":

    question = input("Ask a wildlife migration question: ")

    try:

        result = process_question(question)

        print("\nQUERY RESULT")
        print("=" * 50)

        print("Status:", result["status"])
        print("Interpretation:", result["interpreted_filters"])
        print(
            "Returned records:",
            result["record_count"],
            "(maximum 200; not the total number of matches)"
        )

        for record in result["records"]:
            print(record)

    except Exception as error:

        print("\nQuery processing failed:")
        print(error)