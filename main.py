import os
from datetime import datetime
from enum import Enum
from typing import Any, Optional
from functools import lru_cache

from fastapi import FastAPI, HTTPException, status, Depends
from pydantic import BaseModel, Field
from supabase import Client, create_client
import pytz
from dotenv import load_dotenv

# Завантажуємо змінні з файлу .env для локальної розробки
load_dotenv()

app = FastAPI(
    title="Universal Sports Coaching Ecosystem",
    version="0.1.0",
    description="MVP API for athlete wellness logging and traffic light readiness signals.",
)

class TrafficLightStatus(str, Enum):
    GREEN = "GREEN"
    YELLOW = "YELLOW"
    RED = "RED"

class Athlete(BaseModel):
    id: str
    name: str
    coach_id: str

class WellnessLog(BaseModel):
    id: Optional[str] = None
    athlete_id: str
    date: str # Змінили на str для сумісності з ISO форматом
    sleep_score: int = Field(..., ge=1, le=5)
    muscle_soreness_score: int = Field(..., ge=1, le=5)
    stress_score: int = Field(..., ge=1, le=5)
    traffic_light_status: TrafficLightStatus

class WellnessLogCreate(BaseModel):
    athlete_id: str
    date: str
    sleep_score: int = Field(..., ge=1, le=5)
    muscle_soreness_score: int = Field(..., ge=1, le=5)
    stress_score: int = Field(..., ge=1, le=5)

class CoachDashboardItem(BaseModel):
    athlete: Athlete
    wellness_log: Optional[WellnessLog] = None
    traffic_light_status: Optional[TrafficLightStatus] = None

# ВИПРАВЛЕННЯ 1: Кешування клієнта бази даних
@lru_cache()
def get_supabase_client() -> Client:
    supabase_url = os.getenv("SUPABASE_URL")
    supabase_key = os.getenv("SUPABASE_KEY")

    if not supabase_url or not supabase_key:
        raise RuntimeError("Supabase credentials are not configured in .env file.")

    return create_client(supabase_url, supabase_key)

def calculate_traffic_light_status(
    sleep_score: int,
    muscle_soreness_score: int,
    stress_score: int,
) -> TrafficLightStatus:
    scores = [sleep_score, muscle_soreness_score, stress_score]
    average_score = sum(scores) / len(scores)

    if any(score == 1 for score in scores) or average_score <= 2.5:
        return TrafficLightStatus.RED

    if average_score >= 4.0 and all(score >= 3 for score in scores):
        return TrafficLightStatus.GREEN

    if any(score == 2 for score in scores):
        return TrafficLightStatus.YELLOW

    return TrafficLightStatus.YELLOW

# ВИПРАВЛЕННЯ 2: Використання Depends для підключення
@app.post("/logs/", response_model=WellnessLog, status_code=status.HTTP_201_CREATED)
def create_wellness_log(
    payload: WellnessLogCreate, 
    supabase: Client = Depends(get_supabase_client)
) -> WellnessLog:
    
    try:
        athlete_response = (
            supabase.table("athletes")
            .select("id")
            .eq("id", payload.athlete_id)
            .limit(1)
            .execute()
        )

        if not athlete_response.data:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Athlete not found.",
            )

        traffic_light_status = calculate_traffic_light_status(
            sleep_score=payload.sleep_score,
            muscle_soreness_score=payload.muscle_soreness_score,
            stress_score=payload.stress_score,
        )

        insert_payload: dict[str, Any] = {
            "athlete_id": payload.athlete_id,
            "date": payload.date,
            "sleep_score": payload.sleep_score,
            "muscle_soreness_score": payload.muscle_soreness_score,
            "stress_score": payload.stress_score,
            "traffic_light_status": traffic_light_status.value,
        }

        response = supabase.table("wellness_logs").insert(insert_payload).execute()

        if not response.data:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Wellness log could not be created.",
            )

        return WellnessLog.model_validate(response.data[0])

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unexpected error while creating wellness log: {exc}",
        ) from exc


@app.get("/coach/{coach_id}/dashboard", response_model=list[CoachDashboardItem])
def get_coach_dashboard(
    coach_id: str, 
    supabase: Client = Depends(get_supabase_client)
) -> list[CoachDashboardItem]:
    
    # ВИПРАВЛЕННЯ 3: Правильний час для Києва
    kiev_tz = pytz.timezone('Europe/Kiev')
    today = datetime.now(kiev_tz).date().isoformat()

    try:
        athletes_response = (
            supabase.table("athletes")
            .select("id,name,coach_id")
            .eq("coach_id", coach_id)
            .execute()
        )

        athletes = [Athlete.model_validate(item) for item in athletes_response.data or []]

        if not athletes:
            return []

        athlete_ids = [athlete.id for athlete in athletes]

        logs_response = (
            supabase.table("wellness_logs")
            .select(
                "id,athlete_id,date,sleep_score,"
                "muscle_soreness_score,stress_score,traffic_light_status"
            )
            .in_("athlete_id", athlete_ids)
            .eq("date", today)
            .order("id", desc=True)
            .execute()
        )

        latest_logs_by_athlete_id: dict[str, WellnessLog] = {}

        for item in logs_response.data or []:
            log = WellnessLog.model_validate(item)

            if log.athlete_id not in latest_logs_by_athlete_id:
                latest_logs_by_athlete_id[log.athlete_id] = log

        return [
            CoachDashboardItem(
                athlete=athlete,
                wellness_log=latest_logs_by_athlete_id.get(athlete.id),
                traffic_light_status=(
                    latest_logs_by_athlete_id[athlete.id].traffic_light_status
                    if athlete.id in latest_logs_by_athlete_id
                    else None
                ),
            )
            for athlete in athletes
        ]

    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Unexpected error while loading coach dashboard: {exc}",
        ) from exc