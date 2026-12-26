import unittest
from unittest.mock import patch

from fastapi import HTTPException

from api.main import get_nearby_observations, health_check


class FakeCursor:
    def __init__(self, total_records=0, records=None, execute_error=None):
        self.total_records = total_records
        self.records = records or []
        self.execute_error = execute_error
        self.calls = []
        self.closed = False

    def execute(self, sql, params=None):
        self.calls.append((sql, params))
        if self.execute_error:
            raise self.execute_error

    def fetchone(self):
        return {"total_records": self.total_records}

    def fetchall(self):
        return self.records

    def close(self):
        self.closed = True


class FakeConnection:
    def __init__(self, cursor):
        self.fake_cursor = cursor
        self.closed = False

    def cursor(self, **kwargs):
        return self.fake_cursor

    def close(self):
        self.closed = True


class ApiHealthTests(unittest.TestCase):
    def test_health_returns_200_payload_when_database_is_available(self):
        cursor = FakeCursor()
        connection = FakeConnection(cursor)

        with patch("api.main.get_connection", return_value=connection):
            result = health_check()

        self.assertEqual(
            result,
            {
                "status": "healthy",
                "database_query_engine": "available"
            }
        )
        self.assertEqual(cursor.calls[0][0], "SELECT 1")
        self.assertTrue(cursor.closed)
        self.assertTrue(connection.closed)

    def test_health_returns_503_when_database_connection_fails(self):
        with patch(
            "api.main.get_connection",
            side_effect=RuntimeError("private database diagnostic")
        ):
            with self.assertRaises(HTTPException) as raised:
                health_check()

        self.assertEqual(raised.exception.status_code, 503)
        self.assertEqual(raised.exception.detail, "Database is unavailable.")

    def test_health_closes_resources_when_select_fails(self):
        cursor = FakeCursor(execute_error=RuntimeError("query failed"))
        connection = FakeConnection(cursor)

        with patch("api.main.get_connection", return_value=connection):
            with self.assertRaises(HTTPException) as raised:
                health_check()

        self.assertEqual(raised.exception.status_code, 503)
        self.assertTrue(cursor.closed)
        self.assertTrue(connection.closed)


class NearbyPaginationTests(unittest.TestCase):
    def test_nearby_pagination_keeps_total_count_independent_of_page(self):
        first_cursor = FakeCursor(
            total_records=8,
            records=[{"common_name": "Stork"}, {"common_name": "Gull"}]
        )
        second_cursor = FakeCursor(
            total_records=8,
            records=[{"common_name": "Harrier"}, {"common_name": "Stork"}]
        )
        first_connection = FakeConnection(first_cursor)
        second_connection = FakeConnection(second_cursor)

        with patch(
            "api.main.get_connection",
            side_effect=[first_connection, second_connection]
        ):
            first_page = get_nearby_observations(
                latitude=40.0,
                longitude=20.0,
                radius_km=50,
                species=None,
                limit=2,
                offset=0
            )
            second_page = get_nearby_observations(
                latitude=40.0,
                longitude=20.0,
                radius_km=50,
                species=None,
                limit=2,
                offset=2
            )

        self.assertEqual(first_page["total_records"], 8)
        self.assertEqual(second_page["total_records"], 8)
        self.assertEqual(first_page["returned_records"], 2)
        self.assertEqual(second_page["returned_records"], 2)
        self.assertEqual(first_page["offset"], 0)
        self.assertEqual(second_page["offset"], 2)

        first_count_sql, first_count_params = first_cursor.calls[0]
        second_count_sql, second_count_params = second_cursor.calls[0]
        self.assertIn("COUNT(*) AS total_records", first_count_sql)
        self.assertEqual(first_count_params, second_count_params)

        first_data_sql, first_data_params = first_cursor.calls[1]
        second_data_sql, second_data_params = second_cursor.calls[1]
        self.assertIn("LIMIT %s OFFSET %s", first_data_sql)
        self.assertIn("LIMIT %s OFFSET %s", second_data_sql)
        self.assertEqual(first_data_params[-2:], [2, 0])
        self.assertEqual(second_data_params[-2:], [2, 2])

    def test_nearby_error_does_not_expose_database_details(self):
        cursor = FakeCursor(execute_error=RuntimeError("sensitive diagnostic"))
        connection = FakeConnection(cursor)

        with patch("api.main.get_connection", return_value=connection):
            with self.assertRaises(HTTPException) as raised:
                get_nearby_observations(
                    latitude=40.0,
                    longitude=20.0,
                    radius_km=50,
                    species=None,
                    limit=10,
                    offset=0
                )

        self.assertEqual(raised.exception.status_code, 500)
        self.assertEqual(
            raised.exception.detail,
            "Nearby observation query failed."
        )
        self.assertNotIn(
            "sensitive diagnostic",
            raised.exception.detail
        )
        self.assertTrue(cursor.closed)
        self.assertTrue(connection.closed)


if __name__ == "__main__":
    unittest.main()
