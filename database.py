import os

import mysql.connector
from dotenv import load_dotenv

load_dotenv()


def get_connection():
    """Open a MySQL connection using the local environment configuration."""
    return mysql.connector.connect(
        host=os.getenv("MYSQL_HOST", "127.0.0.1"),
        port=int(os.getenv("MYSQL_PORT", "3305")),
        user=os.getenv("MYSQL_USER", "root"),
        password=os.getenv("MYSQL_PASSWORD", ""),
        database=os.getenv("MYSQL_DATABASE", "student_management_db"),
    )
