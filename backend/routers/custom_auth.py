import asyncio
import logging
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from core.database import get_db
from models.users_profiles import Users_profiles
from services.auth_limits import limit_auth
from services.access import hash_password, verify_password, session_token
from services.email_codes import issue_code, verify_code
from services.email_service import email_configured, send_code_email

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/custom-auth", tags=["custom-auth"], dependencies=[Depends(limit_auth)])

CLINIC_PASSWORD = "logtest121"


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------
class DoctorLoginRequest(BaseModel):
    role: str = "doctor"
    email: str
    password: str


class DoctorRegisterRequest(BaseModel):
    role: str = "doctor"
    full_name: str
    email: str
    password: str
    clinic_password: Optional[str] = None


class VerifyEmailRequest(BaseModel):
    email: str
    code: str


class PatientRequestCodeRequest(BaseModel):
    email: str


class PatientVerifyCodeRequest(BaseModel):
    email: str
    code: str


class PasswordResetRequest(BaseModel):
    email: str = Field(max_length=254)


class PasswordResetConfirm(PasswordResetRequest):
    code: str = Field(max_length=6)
    password: str = Field(min_length=8, max_length=128)
    password_confirmation: str = Field(min_length=8, max_length=128)


class AuthResponse(BaseModel):
    """Unified response. When ``needs_verification`` is true the client must
    collect an emailed code (no session yet); otherwise session fields are set."""
    success: bool
    access_token: Optional[str] = None
    needs_verification: bool = False
    user_id: Optional[str] = None
    role: Optional[str] = None
    full_name: Optional[str] = None
    birth_date: Optional[str] = None
    email: Optional[str] = None
    message: str = ""


# ---------------------------------------------------------------------------
# Doctor registration + email verification (#3)
# ---------------------------------------------------------------------------
@router.post("/register", response_model=AuthResponse)
async def register_doctor(data: DoctorRegisterRequest, db: AsyncSession = Depends(get_db)):
    """Register a doctor. Creates an unverified profile and emails a one-time
    code; the account is usable only after /verify-email."""
    full_name = (data.full_name or "").strip()
    email = (data.email or "").strip().lower()
    password = (data.password or "").strip()

    if not full_name:
        raise HTTPException(status_code=400, detail="ФИО обязательно")
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Введите корректную почту")
    if not password:
        raise HTTPException(status_code=400, detail="Пароль обязателен")
    if data.clinic_password != CLINIC_PASSWORD:
        raise HTTPException(status_code=403, detail="Неверный специальный пароль")

    # Does a doctor with this email already exist?
    existing = await db.execute(
        text("SELECT user_id, email_verified FROM users_profiles WHERE role = 'doctor' AND LOWER(TRIM(email)) = :email"),
        {"email": email},
    )
    row = existing.fetchone()
    if row and row[1]:
        raise HTTPException(status_code=409, detail="Врач с такой почтой уже зарегистрирован")

    if row:
        # Unverified attempt exists — update its details and re-send a new code.
        user_id = row[0]
        await db.execute(
            text("UPDATE users_profiles SET full_name = :full_name, password_hash = :password WHERE user_id = :user_id"),
            {"full_name": full_name, "password": hash_password(password), "user_id": user_id},
        )
    else:
        user_id = str(uuid.uuid4())
        await db.execute(
            text("""
                INSERT INTO users_profiles (user_id, role, full_name, email, password_hash, email_verified)
                VALUES (:user_id, 'doctor', :full_name, :email, :password, FALSE)
            """),
            {"user_id": user_id, "full_name": full_name, "email": email, "password": hash_password(password)},
        )

    code = await issue_code(db, email, "doctor_verify")
    await db.commit()
    await asyncio.to_thread(send_code_email, email, code, "doctor_verify")

    return AuthResponse(
        success=True,
        needs_verification=True,
        email=email,
        message="Код подтверждения отправлен на почту",
    )


@router.post("/verify-email", response_model=AuthResponse)
async def verify_doctor_email(data: VerifyEmailRequest, db: AsyncSession = Depends(get_db)):
    """Confirm a doctor's email with the code they received, then log them in."""
    email = (data.email or "").strip().lower()

    ok = await verify_code(db, email, data.code, "doctor_verify")
    if not ok:
        await db.commit()
        raise HTTPException(status_code=400, detail="Неверный или просроченный код")

    result = await db.execute(
        text("SELECT user_id, full_name FROM users_profiles WHERE role = 'doctor' AND LOWER(TRIM(email)) = :email"),
        {"email": email},
    )
    doc = result.fetchone()
    if not doc:
        await db.commit()
        raise HTTPException(status_code=404, detail="Врач не найден")

    await db.execute(
        text("UPDATE users_profiles SET email_verified = TRUE WHERE user_id = :user_id"),
        {"user_id": doc[0]},
    )
    await db.commit()

    return AuthResponse(
        success=True,
        user_id=doc[0],
        access_token=session_token(doc[0]),
        role="doctor",
        full_name=doc[1],
        message="Почта подтверждена",
    )


@router.post("/login", response_model=AuthResponse)
async def login_doctor(data: DoctorLoginRequest, db: AsyncSession = Depends(get_db)):
    """Doctor login with email + password. If the email was never verified,
    re-send a code and ask the client to verify (code is needed only once)."""
    email = (data.email or "").strip().lower()
    password = (data.password or "").strip()

    if not email:
        raise HTTPException(status_code=400, detail="Введите почту")
    if not password:
        raise HTTPException(status_code=400, detail="Введите пароль")

    result = await db.execute(
        text("SELECT user_id, full_name, password_hash, email_verified FROM users_profiles WHERE role = 'doctor' AND LOWER(TRIM(email)) = :email"),
        {"email": email},
    )
    row = result.fetchone()
    if not row:
        raise HTTPException(status_code=401, detail="Врач с такой почтой не найден")
    if not verify_password(password, row[2] or ""):
        raise HTTPException(status_code=401, detail="Неверный пароль")

    if not row[3]:
        # Never verified — issue a fresh code and route the client to verification.
        code = await issue_code(db, email, "doctor_verify")
        await db.commit()
        await asyncio.to_thread(send_code_email, email, code, "doctor_verify")
        return AuthResponse(
            success=True,
            needs_verification=True,
            email=email,
            message="Требуется подтверждение почты",
        )

    return AuthResponse(
        success=True,
        user_id=row[0],
        access_token=session_token(row[0]),
        role="doctor",
        full_name=row[1],
        message="Успешный вход",
    )


# ---------------------------------------------------------------------------
# Doctor password recovery
# ---------------------------------------------------------------------------
@router.post("/password-reset/request-code", response_model=AuthResponse)
async def request_password_reset(data: PasswordResetRequest, db: AsyncSession = Depends(get_db)):
    email = data.email.strip().lower()
    if "@" not in email:
        raise HTTPException(422, "Введите корректную почту")
    if not email_configured():
        raise HTTPException(503, "Отправка кодов временно недоступна")

    account = await lock_verified_doctor(db, email)
    if account:
        code = await issue_code(db, email, "doctor_password_reset")
        await db.commit()
        await asyncio.to_thread(send_code_email, email, code, "doctor_password_reset")
    return AuthResponse(success=True, message="Если есть подтверждённый аккаунт, код будет отправлен на почту")


async def lock_verified_doctor(db: AsyncSession, email: str) -> str | None:
    profile = Users_profiles
    result = await db.execute(
        select(profile.user_id).where(
            profile.role == "doctor",
            profile.email_verified.is_(True),
            func.lower(func.trim(profile.email)) == email,
        ).order_by(profile.id).with_for_update()
    )
    rows = result.scalars().all()
    return rows[0] if len(rows) == 1 else None


@router.post("/password-reset/confirm", response_model=AuthResponse)
async def confirm_password_reset(data: PasswordResetConfirm, db: AsyncSession = Depends(get_db)):
    email = data.email.strip().lower()
    password = data.password.strip()
    if len(password) < 8 or password != data.password_confirmation.strip():
        raise HTTPException(422, "Пароли должны совпадать и содержать не менее 8 символов")

    account = await lock_verified_doctor(db, email)
    if not account or not await verify_code(db, email, data.code, "doctor_password_reset"):
        await db.commit()
        raise HTTPException(400, "Неверный или просроченный код")

    await db.execute(text("UPDATE users_profiles SET password_hash = :password WHERE user_id = :user_id"),
                     {"password": await asyncio.to_thread(hash_password, password), "user_id": account})
    await db.commit()
    return AuthResponse(success=True, message="Пароль обновлён")


# ---------------------------------------------------------------------------
# Patient login via emailed code (#4)
# ---------------------------------------------------------------------------
@router.post("/patient/request-code", response_model=AuthResponse)
async def patient_request_code(data: PatientRequestCodeRequest, db: AsyncSession = Depends(get_db)):
    """A patient enters the email their doctor registered; we email a login code."""
    email = (data.email or "").strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Введите корректную почту")

    result = await db.execute(
        text("SELECT user_id FROM users_profiles WHERE role = 'patient' AND LOWER(TRIM(email)) = :email"),
        {"email": email},
    )
    if not result.fetchone():
        raise HTTPException(status_code=404, detail="Аккаунт с такой почтой не найден. Обратитесь к вашему врачу.")

    code = await issue_code(db, email, "patient_login")
    await db.commit()
    await asyncio.to_thread(send_code_email, email, code, "patient_login")

    return AuthResponse(success=True, needs_verification=True, email=email, message="Код отправлен на почту")


@router.post("/patient/verify-code", response_model=AuthResponse)
async def patient_verify_code(data: PatientVerifyCodeRequest, db: AsyncSession = Depends(get_db)):
    """Verify the patient's login code and start a session."""
    email = (data.email or "").strip().lower()

    ok = await verify_code(db, email, data.code, "patient_login")
    if not ok:
        await db.commit()
        raise HTTPException(status_code=400, detail="Неверный или просроченный код")

    result = await db.execute(
        text("SELECT user_id, full_name, birth_date FROM users_profiles WHERE role = 'patient' AND LOWER(TRIM(email)) = :email"),
        {"email": email},
    )
    pat = result.fetchone()
    if not pat:
        await db.commit()
        raise HTTPException(status_code=404, detail="Пациент не найден")
    await db.commit()

    return AuthResponse(
        success=True,
        user_id=pat[0],
        access_token=session_token(pat[0]),
        role="patient",
        full_name=pat[1],
        birth_date=str(pat[2]) if pat[2] else None,
        message="Успешный вход",
    )
