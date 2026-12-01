import json
import logging
import os
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated

import mysql.connector
import redis
from fastapi import FastAPI, HTTPException, Path as APIPath, Request
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from database import get_connection


# ---------------------------------------------------------
# APPLICATION CONFIGURATION
# ---------------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(exist_ok=True)

logging.basicConfig(
    filename=BASE_DIR / "student_api.log",
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s",
)

logger = logging.getLogger(__name__)

tags_metadata = [
    {
        "name": "Dashboard",
        "description": "Student API administration portal.",
    },
    {
        "name": "Student Management",
        "description": "Create, retrieve, update and delete student records.",
    },
    {
        "name": "Redis Cache",
        "description": "Redis cache statistics and cache activity history.",
    },
    {
        "name": "System Health",
        "description": "Health checks for FastAPI, MySQL and Redis.",
    },
]

app = FastAPI(
    title="Student Management API",
    description="Student Management API using FastAPI, MySQL and Redis.",
    version="2.2.0",
    openapi_tags=tags_metadata,
    docs_url=None,
    redoc_url="/redoc",
    openapi_url="/openapi.json",
)

app.mount(
    "/static",
    StaticFiles(directory=str(STATIC_DIR)),
    name="static",
)


# ---------------------------------------------------------
# REDIS CONFIGURATION
# ---------------------------------------------------------

r = redis.Redis(
    host=os.getenv("REDIS_HOST", "localhost"),
    port=int(os.getenv("REDIS_PORT", "6379")),
    db=int(os.getenv("REDIS_DB", "0")),
    decode_responses=True,
    socket_connect_timeout=2,
    socket_timeout=2,
)

CACHE_TTL = 60

CACHE_HITS_KEY = "cache:hits"
CACHE_MISSES_KEY = "cache:misses"
CACHE_ACTIVITY_KEY = "cache:activity"


# ---------------------------------------------------------
# PYDANTIC MODELS
# ---------------------------------------------------------

class StudentCreate(BaseModel):
    student_id: int = Field(gt=0, description="Unique student ID")
    name: str = Field(min_length=1, description="Student name")
    department: str = Field(min_length=1, description="Student department")
    year: str = Field(min_length=1, description="Academic year")


class StudentUpdate(BaseModel):
    name: str = Field(min_length=1, description="Student name")
    department: str = Field(min_length=1, description="Student department")
    year: str = Field(min_length=1, description="Academic year")


class StudentRecord(BaseModel):
    student_id: int
    name: str
    department: str
    year: str


class StudentActionResponse(BaseModel):
    message: str
    student_id: int


class CacheStats(BaseModel):
    cache_hits: int
    cache_misses: int
    total_requests: int
    hit_ratio: float


class HealthStatus(BaseModel):
    api: str
    mysql: str
    redis: str


# ---------------------------------------------------------
# REQUEST TIMING MIDDLEWARE
# ---------------------------------------------------------

@app.middleware("http")
async def request_timing_middleware(request: Request, call_next):
    start_time = time.perf_counter()

    try:
        response = await call_next(request)
    except Exception:
        logger.exception(
            "Unhandled API error | %s %s",
            request.method,
            request.url.path,
        )
        raise

    process_time_ms = (time.perf_counter() - start_time) * 1000
    response.headers["X-Process-Time-ms"] = f"{process_time_ms:.3f}"

    logger.info(
        "API REQUEST | %s %s | STATUS=%s | PROCESS_TIME=%.3f ms",
        request.method,
        request.url.path,
        response.status_code,
        process_time_ms,
    )

    return response


# ---------------------------------------------------------
# REDIS CACHE HELPERS
# ---------------------------------------------------------

def record_cache_event(event: str, key: str, duration_ms: float) -> None:
    """Store each cache lookup; newest event is at the start of the list."""
    try:
        event_data = {
            "event": event,
            "key": key,
            "timestamp": datetime.now(timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "duration_ms": round(duration_ms, 3),
        }

        r.lpush(CACHE_ACTIVITY_KEY, json.dumps(event_data))
        r.ltrim(CACHE_ACTIVITY_KEY, 0, 99)

    except redis.RedisError as error:
        logger.warning("Could not record cache event: %s", error)


def increment_counter(counter_key: str) -> None:
    try:
        r.incr(counter_key)
    except redis.RedisError as error:
        logger.warning(
            "Could not increment Redis counter %s: %s",
            counter_key,
            error,
        )


def cache_get(key: str):
    """Read Redis and record HIT/MISS plus Redis lookup duration."""
    start_time = time.perf_counter()

    try:
        cached_data = r.get(key)
        duration_ms = (time.perf_counter() - start_time) * 1000

        if cached_data is not None:
            increment_counter(CACHE_HITS_KEY)
            event = "HIT"
            logger.info(
                "CACHE HIT | KEY=%s | REDIS_LOOKUP=%.3f ms",
                key,
                duration_ms,
            )
        else:
            increment_counter(CACHE_MISSES_KEY)
            event = "MISS"
            logger.info(
                "CACHE MISS | KEY=%s | REDIS_LOOKUP=%.3f ms",
                key,
                duration_ms,
            )

        record_cache_event(event, key, duration_ms)
        return cached_data

    except redis.RedisError as error:
        logger.warning("Redis cache read failed for %s: %s", key, error)
        return None


def cache_set(key: str, value: str) -> None:
    try:
        r.setex(key, CACHE_TTL, value)
        logger.info("CACHE STORED | KEY=%s | TTL=%s seconds", key, CACHE_TTL)
    except redis.RedisError as error:
        logger.warning("Redis cache write failed for %s: %s", key, error)


def invalidate_student_cache(student_id: int | None = None) -> None:
    """Invalidate all-students and optional individual-student cache keys."""
    keys = ["cache:students:all"]

    if student_id is not None:
        keys.append(f"cache:student:{student_id}")

    try:
        r.delete(*keys)
        logger.info("CACHE INVALIDATED | KEYS=%s", keys)
    except redis.RedisError as error:
        logger.warning("Redis cache invalidation failed: %s", error)


# ---------------------------------------------------------
# ROOT, PORTAL AND SWAGGER DOCUMENTATION
# ---------------------------------------------------------

@app.get("/", include_in_schema=False)
def home():
    return {
        "message": "Student Management API is running",
        "portal": "/docs",
        "swagger": "/swagger",
        "health": "/health",
    }


@app.get("/docs", include_in_schema=False, tags=["Dashboard"])
def custom_docs_portal():
    portal_file = STATIC_DIR / "admin-portal.html"

    if not portal_file.exists():
        raise HTTPException(
            status_code=404,
            detail="admin-portal.html was not found in the static folder.",
        )

    return FileResponse(portal_file)


@app.get("/dashboard", include_in_schema=False, tags=["Dashboard"])
def dashboard():
    dashboard_file = STATIC_DIR / "dashboard.html"

    if not dashboard_file.exists():
        raise HTTPException(
            status_code=404,
            detail="dashboard.html was not found in the static folder.",
        )

    return FileResponse(dashboard_file)


@app.get("/swagger", include_in_schema=False)
def swagger_documentation():
    return get_swagger_ui_html(
        openapi_url=app.openapi_url,
        title="Student Management API Documentation",
        swagger_ui_parameters={
            "tryItOutEnabled": True,
            "filter": True,
            "displayRequestDuration": True,
            "docExpansion": "list",
        },
    )


# ---------------------------------------------------------
# CREATE STUDENT
# ---------------------------------------------------------

@app.post(
    "/students",
    response_model=StudentActionResponse,
    status_code=201,
    tags=["Student Management"],
    summary="Create a student",
)
def create_student(student: StudentCreate):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()

        query = """
            INSERT INTO students
                (student_id, name, department, year)
            VALUES (%s, %s, %s, %s)
        """

        values = (
            student.student_id,
            student.name.strip(),
            student.department.strip(),
            student.year.strip(),
        )

        cursor.execute(query, values)
        connection.commit()

        invalidate_student_cache(student.student_id)
        logger.info("STUDENT CREATED | ID=%s", student.student_id)

        return StudentActionResponse(
            message="Student created successfully",
            student_id=student.student_id,
        )

    except mysql.connector.IntegrityError:
        if connection:
            connection.rollback()
        raise HTTPException(
            status_code=409,
            detail="A student with this ID already exists.",
        )

    except mysql.connector.Error as error:
        if connection:
            connection.rollback()
        logger.exception("MySQL error while creating student")
        raise HTTPException(status_code=500, detail=str(error))

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


# ---------------------------------------------------------
# GET ALL STUDENTS
# ---------------------------------------------------------

@app.get(
    "/students",
    response_model=list[StudentRecord],
    tags=["Student Management"],
    summary="Get all students",
)
def get_students():
    cache_key = "cache:students:all"
    cached_data = cache_get(cache_key)

    if cached_data is not None:
        try:
            return json.loads(cached_data)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON found in cache key %s", cache_key)

    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT student_id, name, department, year
            FROM students
            ORDER BY student_id
            """
        )

        students = cursor.fetchall()
        for student in students:
            student["student_id"] = int(student["student_id"])

        cache_set(cache_key, json.dumps(students, default=str))
        logger.info("MYSQL READ | ALL STUDENTS | COUNT=%s", len(students))
        return students

    except mysql.connector.Error as error:
        logger.exception("MySQL error while retrieving students")
        raise HTTPException(status_code=500, detail=str(error))

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


# ---------------------------------------------------------
# GET STUDENT BY ID
# ---------------------------------------------------------

@app.get(
    "/students/{student_id}",
    response_model=StudentRecord,
    tags=["Student Management"],
    summary="Get a student by ID",
)
def get_student(student_id: Annotated[int, APIPath(gt=0)]):
    cache_key = f"cache:student:{student_id}"
    cached_data = cache_get(cache_key)

    if cached_data is not None:
        try:
            return json.loads(cached_data)
        except json.JSONDecodeError:
            logger.warning("Invalid JSON found in cache key %s", cache_key)

    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor(dictionary=True)
        cursor.execute(
            """
            SELECT student_id, name, department, year
            FROM students
            WHERE student_id = %s
            """,
            (student_id,),
        )

        student = cursor.fetchone()
        if student is None:
            raise HTTPException(status_code=404, detail="Student not found")

        student["student_id"] = int(student["student_id"])
        cache_set(cache_key, json.dumps(student, default=str))
        logger.info("MYSQL READ | STUDENT ID=%s", student_id)
        return student

    except mysql.connector.Error as error:
        logger.exception("MySQL error while retrieving student %s", student_id)
        raise HTTPException(status_code=500, detail=str(error))

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


# ---------------------------------------------------------
# UPDATE STUDENT
# ---------------------------------------------------------

@app.put(
    "/students/{student_id}",
    response_model=StudentActionResponse,
    tags=["Student Management"],
    summary="Update a student",
)
def update_student(
    student_id: Annotated[int, APIPath(gt=0)],
    student: StudentUpdate,
):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()
        cursor.execute(
            """
            UPDATE students
            SET name = %s,
                department = %s,
                year = %s
            WHERE student_id = %s
            """,
            (
                student.name.strip(),
                student.department.strip(),
                student.year.strip(),
                student_id,
            ),
        )

        if cursor.rowcount == 0:
            cursor.execute(
                "SELECT student_id FROM students WHERE student_id = %s",
                (student_id,),
            )
            if cursor.fetchone() is None:
                raise HTTPException(
                    status_code=404,
                    detail="Student not found",
                )

        connection.commit()
        invalidate_student_cache(student_id)
        logger.info("STUDENT UPDATED | ID=%s", student_id)

        return StudentActionResponse(
            message="Student updated successfully",
            student_id=student_id,
        )

    except mysql.connector.Error as error:
        if connection:
            connection.rollback()
        logger.exception("MySQL error while updating student %s", student_id)
        raise HTTPException(status_code=500, detail=str(error))

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


# ---------------------------------------------------------
# DELETE STUDENT
# ---------------------------------------------------------

@app.delete(
    "/students/{student_id}",
    response_model=StudentActionResponse,
    tags=["Student Management"],
    summary="Delete a student",
)
def delete_student(student_id: Annotated[int, APIPath(gt=0)]):
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()
        cursor.execute(
            "DELETE FROM students WHERE student_id = %s",
            (student_id,),
        )

        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Student not found")

        connection.commit()
        invalidate_student_cache(student_id)
        logger.info("STUDENT DELETED | ID=%s", student_id)

        return StudentActionResponse(
            message="Student deleted successfully",
            student_id=student_id,
        )

    except mysql.connector.Error as error:
        if connection:
            connection.rollback()
        logger.exception("MySQL error while deleting student %s", student_id)
        raise HTTPException(status_code=500, detail=str(error))

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()


# ---------------------------------------------------------
# REDIS CACHE STATISTICS
# ---------------------------------------------------------

@app.get(
    "/cache/stats",
    response_model=CacheStats,
    tags=["Redis Cache"],
    summary="Get Redis cache statistics",
)
def get_cache_stats():
    try:
        hits = int(r.get(CACHE_HITS_KEY) or 0)
        misses = int(r.get(CACHE_MISSES_KEY) or 0)
        total_requests = hits + misses
        hit_ratio = hits / total_requests if total_requests > 0 else 0.0

        return CacheStats(
            cache_hits=hits,
            cache_misses=misses,
            total_requests=total_requests,
            hit_ratio=round(hit_ratio, 4),
        )

    except redis.RedisError:
        logger.exception("Could not retrieve Redis cache statistics")
        raise HTTPException(status_code=503, detail="Redis is unavailable")


# ---------------------------------------------------------
# REDIS CACHE ACTIVITY LOGS
# ---------------------------------------------------------

@app.get(
    "/cache/logs",
    tags=["Redis Cache"],
    summary="Get recent Redis cache HIT and MISS events",
)
def get_cache_logs():
    try:
        records = r.lrange(CACHE_ACTIVITY_KEY, 0, 99)
        events = []

        for record in records:
            try:
                events.append(json.loads(record))
            except json.JSONDecodeError:
                logger.warning("Skipping invalid cache activity record")

        return {"total_events": len(events), "events": events}

    except redis.RedisError:
        logger.exception("Could not retrieve Redis cache activity")
        raise HTTPException(
            status_code=503,
            detail="Unable to retrieve Redis cache logs",
        )


# ---------------------------------------------------------
# SYSTEM HEALTH
# ---------------------------------------------------------

@app.get(
    "/health",
    response_model=HealthStatus,
    tags=["System Health"],
    summary="Check API, MySQL and Redis health",
)
def health_check():
    mysql_status = "offline"
    redis_status = "offline"
    connection = None
    cursor = None

    try:
        connection = get_connection()
        cursor = connection.cursor()
        cursor.execute("SELECT 1")
        cursor.fetchone()
        mysql_status = "online"

    except mysql.connector.Error:
        logger.exception("MySQL health check failed")

    finally:
        if cursor:
            cursor.close()
        if connection and connection.is_connected():
            connection.close()

    try:
        if r.ping():
            redis_status = "online"
    except redis.RedisError:
        logger.exception("Redis health check failed")

    return HealthStatus(
        api="online",
        mysql=mysql_status,
        redis=redis_status,
    )
