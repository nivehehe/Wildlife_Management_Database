import psycopg2

try:
    connection = psycopg2.connect(
        host="localhost",
        database="wildlife_migration_db",
        user="postgres",
        password="postgres123",
        port="5432"
    )

    print("Connected to PostgreSQL successfully!")

    cursor = connection.cursor()

    cursor.execute("SELECT PostGIS_Version();")
    result = cursor.fetchone()

    print("PostGIS Version:", result[0])

    cursor.close()
    connection.close()

    print("Connection closed successfully.")

except Exception as e:
    print("Connection failed:", e)
