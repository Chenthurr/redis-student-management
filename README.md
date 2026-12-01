# Redis Student Management System

A student CRUD application built with **FastAPI**, **MySQL** and **Redis**, with a browser-based administration portal.

## Features

- Create, retrieve, update and delete student records.
- MySQL persistence for student data.
- Redis caching for student retrieval, with a 60-second TTL.
- Cache hit/miss counters and a recent cache activity log.
- API request timing via the `X-Process-Time-ms` response header.
- Custom administration portal at `/docs`.
- Health endpoint for the API, MySQL and Redis.

## Project structure

```text
.
├── api.py
├── database.py
├── requirements.txt
├── .env.example
├── .gitignore
└── static/
    ├── admin-portal.html
    └── dashboard.html
```

## Prerequisites

- Python 3.10+
- MySQL Server
- Docker Desktop (for Redis) or a local Redis server

## 1. Clone and create a virtual environment

```powershell
git clone https://github.com/Chenthurr/redis-student-management.git
cd redis-student-management
python -m venv venv
.\venv\Scripts\Activate.ps1
```

## 2. Install dependencies

```powershell
pip install -r requirements.txt
```

## 3. Configure environment variables

Copy `.env.example` to `.env` and update the MySQL credentials and port for your local installation.

```powershell
Copy-Item .env.example .env
```

Never commit your real `.env` file or database password.

## 4. Create the MySQL database and table

Run the following SQL in MySQL Workbench or your MySQL client:

```sql
CREATE DATABASE IF NOT EXISTS student_management_db;
USE student_management_db;

CREATE TABLE IF NOT EXISTS students (
    student_id INT PRIMARY KEY,
    name VARCHAR(255) NOT NULL,
    department VARCHAR(100) NOT NULL,
    year VARCHAR(50) NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        ON UPDATE CURRENT_TIMESTAMP
);
```

Set `MYSQL_PORT` in `.env` to the port used by your MySQL server.

## 5. Start Redis

With Docker:

```powershell
docker run -d --name my-redis -p 6379:6379 redis:latest
```

For an existing container:

```powershell
docker start my-redis
docker exec -it my-redis redis-cli ping
```

The expected response is `PONG`.

## 6. Run the FastAPI application

```powershell
python -m uvicorn api:app --reload
```

Open these URLs:

| URL | Purpose |
| --- | --- |
| http://127.0.0.1:8000/docs | Student administration portal |
| http://127.0.0.1:8000/swagger | Swagger API explorer |
| http://127.0.0.1:8000/openapi.json | OpenAPI schema |
| http://127.0.0.1:8000/health | API, MySQL and Redis health |
| http://127.0.0.1:8000/cache/stats | Redis cache counters |
| http://127.0.0.1:8000/cache/logs | Recent cache events |

## API endpoints

| Method | Endpoint | Description |
| --- | --- | --- |
| POST | `/students` | Create a student |
| GET | `/students` | Retrieve all students |
| GET | `/students/{student_id}` | Retrieve one student |
| PUT | `/students/{student_id}` | Update a student |
| DELETE | `/students/{student_id}` | Delete a student |
| GET | `/cache/stats` | Cache counters and hit ratio |
| GET | `/cache/logs` | Recent HIT/MISS events |
| GET | `/health` | Service health |

### Example student JSON

```json
{
  "student_id": 101,
  "name": "Alex",
  "department": "Artificial Intelligence and Data Science",
  "year": "Final Year"
}
```

## Cache demonstration

1. Create a student or use an existing student ID.
2. Request `GET /students/{student_id}` once. This should produce a cache MISS when the key is not cached.
3. Repeat the same request before the TTL expires. This should produce a cache HIT.
4. Open the Cache Activity Explorer in the portal and refresh the event timeline.

The recorded lookup duration measures the Redis lookup itself; it is not the total MySQL/API request duration.

## Notes

- The default Redis connection is `localhost:6379`. Configure `REDIS_HOST`, `REDIS_PORT` and `REDIS_DB` if needed.
- Keep local secrets in `.env`; use `.env.example` only as a template.
- This project is intended for local development and demonstration. Add authentication and production deployment hardening before exposing it publicly.
