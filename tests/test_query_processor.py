import unittest
import json
from datetime import date
from unittest.mock import Mock, patch

from nlp.query_processor import (
    _compile_condition,
    interpret_question,
    process_question,
)


def compile_question(question):
    interpreted = interpret_question(question)
    return _compile_condition(interpreted["condition_expression"])


class ConditionParserTests(unittest.TestCase):
    def test_existing_threshold_and_filter_interpretation(self):
        interpreted = interpret_question(
            "Find White Stork observations where temperature exceeded 25 "
            "during June 2014."
        )
        self.assertEqual(interpreted["operation"], "threshold")
        self.assertEqual(interpreted["species"], "White Stork")
        self.assertEqual(interpreted["start_date"].isoformat(), "2014-06-01")
        self.assertEqual(interpreted["end_date"].isoformat(), "2014-06-30")
        self.assertEqual(
            _compile_condition(interpreted["condition_expression"]),
            ("m.temperature_c > %s", [25.0])
        )

    def test_date_position_does_not_remove_environmental_conditions(self):
        questions = [
            (
                "Find White Stork observations during June 2014 where "
                "temperature above 25 and NDVI below 0.4.",
                "(m.temperature_c > %s AND m.ndvi < %s)"
            ),
            (
                "Find White Stork observations where temperature above 25 "
                "during June 2014 and NDVI below 0.4.",
                "(m.temperature_c > %s AND m.ndvi < %s)"
            ),
            (
                "Find White Stork observations where temperature above 25 "
                "and during June 2014 and NDVI below 0.4.",
                "(m.temperature_c > %s AND m.ndvi < %s)"
            ),
        ]
        for question, expected_sql in questions:
            with self.subTest(question=question):
                interpreted = interpret_question(question)
                self.assertEqual(
                    (interpreted["start_date"].isoformat(),
                     interpreted["end_date"].isoformat()),
                    ("2014-06-01", "2014-06-30")
                )
                self.assertEqual(
                    _compile_condition(interpreted["condition_expression"]),
                    (expected_sql, [25.0, 0.4])
                )

        end_date_question = (
            "Find White Stork observations where temperature above 25 "
            "during June 2014."
        )
        self.assertEqual(
            compile_question(end_date_question),
            ("m.temperature_c > %s", [25.0])
        )

    def test_existing_multi_condition_and(self):
        sql, params = compile_question(
            "Find White Stork observations where temperature is greater than "
            "25 and NDVI is below 0.4 during June 2014."
        )
        self.assertEqual(
            sql,
            "(m.temperature_c > %s AND m.ndvi < %s)"
        )
        self.assertEqual(params, [25.0, 0.4])

    def test_existing_wind_speed_at_least_condition(self):
        sql, params = compile_question(
            "Find Western Marsh Harrier observations where wind speed is "
            "at least 5 during June 2014."
        )
        self.assertEqual(sql, "m.wind_speed_ms >= %s")
        self.assertEqual(params, [5.0])

    def test_symbol_comparison_operators(self):
        for symbol, sql_operator in [
            (">", ">"),
            ("<", "<"),
            (">=", ">="),
            ("<=", "<="),
            ("=", "="),
        ]:
            with self.subTest(operator=symbol):
                sql, params = compile_question(
                    f"Find observations where temperature {symbol} 20."
                )
                self.assertEqual(sql, f"m.temperature_c {sql_operator} %s")
                self.assertEqual(params, [20.0])

    def test_range_queries_compile_for_all_environmental_variables(self):
        cases = {
            "temperature": "temperature_c",
            "precipitation": "precipitation_mm",
            "wind speed": "wind_speed_ms",
            "NDVI": "ndvi",
            "EVI": "evi",
        }
        for phrase, column in cases.items():
            with self.subTest(variable=phrase):
                sql, params = compile_question(
                    f"Find observations where {phrase} is between 20 and 30."
                )
                self.assertEqual(
                    sql, f"m.{column} BETWEEN %s AND %s"
                )
                self.assertEqual(params, [20.0, 30.0])

    def test_or_expression(self):
        sql, params = compile_question(
            "Find observations where temperature is above 30 or "
            "wind speed is above 5."
        )
        self.assertEqual(
            sql,
            "(m.temperature_c > %s OR m.wind_speed_ms > %s)"
        )
        self.assertEqual(params, [30.0, 5.0])

    def test_parentheses_and_operator_precedence(self):
        sql, params = compile_question(
            "Find observations where temperature is above 25 and "
            "(NDVI is below 0.4 or EVI is above 0.6)."
        )
        self.assertEqual(
            sql,
            "(m.temperature_c > %s AND "
            "(m.ndvi < %s OR m.evi > %s))"
        )
        self.assertEqual(params, [25.0, 0.4, 0.6])

        sql, _ = compile_question(
            "Find observations where temperature above 25 or "
            "NDVI below 0.4 and EVI above 0.6."
        )
        self.assertEqual(
            sql,
            "(m.temperature_c > %s OR "
            "(m.ndvi < %s AND m.evi > %s))"
        )

    def test_missing_and_available_predicates(self):
        cases = {
            "Find observations where NDVI is missing.":
                ("m.ndvi IS NULL", []),
            "Find observations where EVI is null.":
                ("m.evi IS NULL", []),
            "Find observations where EVI is available.":
                ("m.evi IS NOT NULL", []),
            "Find observations where NDVI is not missing.":
                ("m.ndvi IS NOT NULL", []),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                self.assertEqual(compile_question(question), expected)

    def test_invalid_or_incomplete_conditions_raise_value_error(self):
        invalid_questions = [
            "Find observations where temperature is between 30 and 20.",
            "Find observations where temperature above.",
            "Find observations where temperature is not above 20.",
            "Find observations where humidity is above 20.",
            "Find observations where (temperature above 20.",
            "Find observations where temperature above 20).",
        ]
        for question in invalid_questions:
            with self.subTest(question=question):
                with self.assertRaises(ValueError):
                    interpret_question(question)

    def test_invalid_or_ambiguous_cross_species_questions_raise_value_error(self):
        for question in [
            "Which species had the highest average?",
            "Compare average values of three species.",
            "Show migration locations.",
        ]:
            with self.subTest(question=question):
                with self.assertRaises(ValueError):
                    interpret_question(question)

    def test_retrieval_and_average_queries_remain_supported(self):
        location = interpret_question(
            "Where was White Stork on 15 June 2014?"
        )
        self.assertEqual(location["operation"], "retrieve")
        self.assertEqual(location["start_date"].isoformat(), "2014-06-15")

        average = interpret_question(
            "What was the average temperature of White Stork during June 2014?"
        )
        self.assertEqual(average["operation"], "average")
        self.assertEqual(average["variable"], "temperature_c")

    def test_species_retrieval_does_not_require_a_date(self):
        interpreted = interpret_question(
            "Show migration locations of the Western Marsh Harrier."
        )
        self.assertEqual(interpreted["operation"], "retrieve")
        self.assertEqual(interpreted["species"], "Western Marsh Harrier")
        self.assertIsNone(interpreted["start_date"])
        self.assertIsNone(interpreted["end_date"])

        cursor = Mock()
        cursor.fetchone.return_value = {"total_matches": 360}
        cursor.fetchall.return_value = [{"common_name": "Western Marsh Harrier"}]
        connection = Mock()
        connection.cursor.return_value = cursor
        with patch("nlp.query_processor.psycopg2.connect", return_value=connection):
            result = process_question(
                "Show migration locations of the Western Marsh Harrier."
            )

        self.assertEqual(result["total_matches"], 360)
        self.assertEqual(result["returned_records"], 1)
        count_sql, count_params = cursor.execute.call_args_list[0].args
        data_sql, data_params = cursor.execute.call_args_list[1].args
        self.assertEqual(count_params, ["Western Marsh Harrier"])
        self.assertEqual(data_params, ["Western Marsh Harrier"])
        self.assertNotIn("observation_date BETWEEN", count_sql)
        self.assertNotIn("observation_date BETWEEN", data_sql)
        self.assertNotIn("LIMIT 200", data_sql)

    def test_cross_species_maximum_average_interpretation_and_sql(self):
        question = (
            "Which species had the highest average wind speed during 2014?"
        )
        interpreted = interpret_question(question)
        self.assertEqual(interpreted["operation"], "cross_species_max_average")
        self.assertIsNone(interpreted["species"])
        self.assertEqual(interpreted["variable"], "wind_speed_ms")
        self.assertEqual(interpreted["start_date"], date(2014, 1, 1))
        self.assertEqual(interpreted["end_date"], date(2014, 12, 31))

        cursor = Mock()
        cursor.fetchall.return_value = [
            {"common_name": "Harrier", "average_value": 6.0,
             "valid_records": 10, "missing_records": 0, "total_records": 10},
            {"common_name": "Stork", "average_value": 4.0,
             "valid_records": 10, "missing_records": 0, "total_records": 10},
            {"common_name": "Gull", "average_value": 3.0,
             "valid_records": 10, "missing_records": 0, "total_records": 10},
        ]
        connection = Mock()
        connection.cursor.return_value = cursor
        with patch("nlp.query_processor.psycopg2.connect", return_value=connection):
            result = process_question(question)

        sql, params = cursor.execute.call_args.args
        self.assertIn("AVG(m.wind_speed_ms)", sql)
        self.assertIn("GROUP BY s.species_id, s.common_name", sql)
        self.assertIn("ORDER BY average_value DESC NULLS LAST", sql)
        self.assertEqual(params, [date(2014, 1, 1), date(2014, 12, 31)])
        self.assertEqual(result["total_matches"], 30)
        self.assertEqual(result["returned_records"], 3)
        self.assertEqual(result["highest_average"]["species"], "Harrier")
        self.assertEqual(len(result["records"]), 3)

    def test_cross_species_average_preserves_null_counts(self):
        question = "Compare average NDVI values of three species."
        interpreted = interpret_question(question)
        self.assertEqual(interpreted["operation"], "cross_species_average")
        self.assertEqual(interpreted["variable"], "ndvi")
        self.assertIsNone(interpreted["start_date"])

        cursor = Mock()
        cursor.fetchall.return_value = [
            {"common_name": "Gull", "average_value": 0.4,
             "valid_records": 2, "missing_records": 1, "total_records": 3},
            {"common_name": "Harrier", "average_value": None,
             "valid_records": 0, "missing_records": 3, "total_records": 3},
            {"common_name": "Stork", "average_value": 0.6,
             "valid_records": 2, "missing_records": 1, "total_records": 3},
        ]
        connection = Mock()
        connection.cursor.return_value = cursor
        with patch("nlp.query_processor.psycopg2.connect", return_value=connection):
            result = process_question(question)

        sql, params = cursor.execute.call_args.args
        self.assertIn("AVG(m.ndvi)", sql)
        self.assertIn("COUNT(m.ndvi) AS valid_records", sql)
        self.assertIn("COUNT(*) - COUNT(m.ndvi) AS missing_records", sql)
        self.assertNotIn("COALESCE", sql.upper())
        self.assertEqual(params, [])
        self.assertEqual(result["total_matches"], 9)
        self.assertEqual(result["returned_records"], 3)
        self.assertEqual(result["records"][1]["average_value"], None)

    def test_threshold_date_phrasings_and_precipitation_units(self):
        cases = [
            (
                "On which dates did precipitation exceed 10 mm for the White Stork?",
                "White Stork"
            ),
            (
                "Find White Stork observations where precipitation was above 10 mm.",
                "White Stork"
            ),
            (
                "Which dates had precipitation greater than 10 mm for the "
                "Lesser Black-backed Gull?",
                "Lesser Black-backed Gull"
            ),
            (
                "Find observations where precipitation exceeded 10 mm.",
                None
            ),
            ("When was precipitation greater than 10 mm?", None),
            ("Show dates with rainfall above 10 mm.", None),
        ]
        for question, species in cases:
            with self.subTest(question=question):
                interpreted = interpret_question(question)
                self.assertEqual(interpreted["operation"], "threshold")
                self.assertEqual(interpreted["species"], species)
                self.assertEqual(
                    interpreted["variable"], "precipitation_mm"
                )
                self.assertIsNone(interpreted["start_date"])
                self.assertIsNone(interpreted["end_date"])
                self.assertEqual(
                    interpreted["threshold_conditions"][0],
                    {
                        "variable": "precipitation_mm",
                        "operator": ">",
                        "value": 10.0
                    }
                )
                self.assertEqual(
                    _compile_condition(interpreted["condition_expression"]),
                    ("m.precipitation_mm > %s", [10.0])
                )

        cursor = Mock()
        cursor.fetchone.return_value = {"total_matches": 12}
        cursor.fetchall.return_value = [{"observation_date": date(2014, 1, 3)}]
        connection = Mock()
        connection.cursor.return_value = cursor
        with patch("nlp.query_processor.psycopg2.connect", return_value=connection):
            result = process_question(cases[0][0])

        count_sql, count_params = cursor.execute.call_args_list[0].args
        data_sql, data_params = cursor.execute.call_args_list[1].args
        self.assertIn("m.precipitation_mm > %s", count_sql)
        self.assertIn("m.precipitation_mm > %s", data_sql)
        self.assertEqual(count_params, ["White Stork", 10.0])
        self.assertEqual(data_params, count_params)
        self.assertEqual(result["total_matches"], 12)
        self.assertEqual(result["returned_records"], 1)

    def test_temperature_and_wind_units_are_accepted(self):
        examples = [
            (
                "Find observations where temperature was above 25 °C.",
                "m.temperature_c > %s"
            ),
            (
                "Find observations where wind speed was above 5 m/s.",
                "m.wind_speed_ms > %s"
            ),
        ]
        for question, expected_sql in examples:
            with self.subTest(question=question):
                self.assertEqual(
                    compile_question(question),
                    (expected_sql, [25.0] if "temperature" in question else [5.0])
                )

    def test_average_aliases_resolve_through_environmental_allowlist(self):
        cases = {
            "What was the average rainfall for White Stork during June 2014?":
                "precipitation_mm",
            "What was the average temperature_c for White Stork during June 2014?":
                "temperature_c",
            "What was the average precipitation_mm for White Stork during June 2014?":
                "precipitation_mm",
            "What was the average wind_speed for White Stork during June 2014?":
                "wind_speed_ms",
            "What was the average wind_speed_ms for White Stork during June 2014?":
                "wind_speed_ms",
        }
        for question, column in cases.items():
            with self.subTest(question=question):
                self.assertEqual(
                    interpret_question(question)["variable"], column
                )

    def test_condition_tree_is_json_serializable_and_keeps_grouping(self):
        tree = interpret_question(
            "Find observations where temperature above 25 and "
            "(NDVI below 0.4 or EVI above 0.6)."
        )["condition_expression"]
        self.assertEqual(tree["kind"], "and")
        self.assertEqual(tree["right"]["kind"], "or")
        self.assertEqual(tree["left"]["column"], "temperature_c")
        self.assertEqual(tree["right"]["left"]["column"], "ndvi")
        self.assertEqual(tree["right"]["right"]["column"], "evi")
        self.assertEqual(json.loads(json.dumps(tree)), tree)

    def test_threshold_response_keeps_tree_and_reports_total_matches(self):
        class FakeCursor:
            def __init__(self):
                self.calls = []

            def execute(self, sql, params):
                self.calls.append((sql, params))

            def fetchone(self):
                return {"total_matches": 350}

            def fetchall(self):
                return [{"observation_date": date(2014, 1, 1)}]

            def close(self):
                pass

        class FakeConnection:
            def __init__(self, cursor):
                self.fake_cursor = cursor

            def cursor(self, **kwargs):
                return self.fake_cursor

            def close(self):
                pass

        fake_cursor = FakeCursor()
        fake_connection = FakeConnection(fake_cursor)
        question = (
            "Find observations where temperature above 25 and "
            "(NDVI below 0.4 or EVI above 0.6)."
        )
        with patch(
            "nlp.query_processor.psycopg2.connect",
            return_value=fake_connection
        ):
            result = process_question(question)

        self.assertEqual(result["record_count"], 1)
        self.assertEqual(result["returned_records"], 1)
        self.assertEqual(result["total_matches"], 350)
        expression = result["interpreted_filters"]["condition_expression"]
        self.assertEqual(expression["kind"], "and")
        self.assertEqual(expression["right"]["kind"], "or")
        self.assertEqual(json.loads(json.dumps(expression)), expression)
        self.assertEqual(fake_cursor.calls[0][1], fake_cursor.calls[1][1])
        self.assertIn("WHERE", fake_cursor.calls[0][0])
        self.assertNotIn("sql", result)


if __name__ == "__main__":
    unittest.main()
