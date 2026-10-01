import os
from datetime import datetime, timezone

import httpx
from dotenv import load_dotenv
from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()

# =========================================================
# CONFIGURAÇÃO
# =========================================================

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_ALLOWED_USER_ID = int(os.environ["TELEGRAM_ALLOWED_USER_ID"])

BASE_URL = os.getenv("BASE_URL", "https://www.gymrats.app/api")

AUTHORIZATION = os.environ["AUTHORIZATION"]
X_SIGNATURE = os.environ["X_SIGNATURE"]
RAT_APP_VERSION = os.environ["RAT_APP_VERSION"]
RAT_APP_PLATFORM = os.environ["RAT_APP_PLATFORM"]
RAT_TIMEZONE = os.getenv("RAT_TIMEZONE", "GMT")

CHALLENGE_ID = int(os.environ["CHALLENGE_ID"])


# =========================================================
# DESTINO DA PUBLICAÇÃO
# =========================================================

# False = somente seu perfil
# True  = perfil + desafio
PUBLISH_TO_CHALLENGE = False


# =========================================================
# ATIVIDADES
# =========================================================

ACTIVITIES = {
    "food": {"name": "Alimentação saudável", "emoji": "🥗", "platform_activity_id": 102},
    "strength": {"name": "Musculação", "emoji": "💪", "platform_activity_id": 56},
    "walking": {"name": "Caminhada", "emoji": "🚶", "platform_activity_id": 1},
}


# =========================================================
# HELPERS
# =========================================================


def is_allowed(update: Update) -> bool:
    return update.effective_user is not None and update.effective_user.id == TELEGRAM_ALLOWED_USER_ID


def gymrats_headers(api_version: str) -> dict:
    return {
        "Accept": "application/json",
        "Content-Type": "application/json",
        "Authorization": AUTHORIZATION,
        "x-signature": X_SIGNATURE,
        "api-version": api_version,
        "rat-app-version": RAT_APP_VERSION,
        "rat-app-platform": RAT_APP_PLATFORM,
        "rat-timezone": RAT_TIMEZONE,
    }


def upload_headers() -> dict:
    return {
        "Content-Type": "image/jpg",
        "x-signature": X_SIGNATURE,
        "rat-app-version": RAT_APP_VERSION,
        "rat-app-platform": RAT_APP_PLATFORM,
        "rat-timezone": RAT_TIMEZONE,
    }


def parse_caption(caption: str | None) -> dict:
    """
    Sem legenda:
        alimentação saudável

    45:
        musculação, 45 minutos

    45 3.8:
        caminhada, 45 minutos, 3.8 km
    """

    if not caption or not caption.strip():
        return {"activity": "food", "duration_minutes": None, "distance": None}

    parts = caption.strip().replace(",", ".").split()

    if len(parts) == 1:
        try:
            minutes = int(parts[0])
        except ValueError:
            raise ValueError("Para musculação, envie somente os minutos.\n" "Exemplo: 45")

        if minutes <= 0 or minutes > 1440:
            raise ValueError("Duração inválida.")

        return {"activity": "strength", "duration_minutes": minutes, "distance": None}

    if len(parts) == 2:
        try:
            minutes = int(parts[0])
            distance = float(parts[1])
        except ValueError:
            raise ValueError("Para caminhada use:\n" "minutos distância\n\n" "Exemplo: 45 3.8")

        if minutes <= 0 or minutes > 1440:
            raise ValueError("Duração inválida.")

        if distance <= 0 or distance > 1000:
            raise ValueError("Distância inválida.")

        return {"activity": "walking", "duration_minutes": minutes, "distance": distance}

    raise ValueError("Legenda não reconhecida.\n\n" "🥗 Alimentação: sem legenda\n" "💪 Musculação: 45\n" "🚶 Caminhada: 45 3.8")


# =========================================================
# COMANDOS
# =========================================================


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    destination = "perfil + desafio" if PUBLISH_TO_CHALLENGE else "somente seu perfil"

    await update.message.reply_text(
        "GymRats Bot ✅\n\n"
        "Envie uma foto diretamente.\n\n"
        "🥗 Alimentação:\n"
        "foto sem legenda\n\n"
        "💪 Musculação:\n"
        "foto + `45`\n\n"
        "🚶 Caminhada:\n"
        "foto + `45 3.8`\n\n"
        f"📍 Publicação atual: {destination}",
        parse_mode="Markdown",
    )


async def checkin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    await update.message.reply_text(
        "📷 Envie a foto.\n\n" "Sem legenda → 🥗 Alimentação\n" "45 → 💪 Musculação 45 min\n" "45 3.8 → 🚶 Caminhada 45 min / 3,8 km"
    )


async def cancelar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    await update.message.reply_text("Não há nenhum check-in pendente.")


async def meu_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    await update.message.reply_text(f"Seu user_id é: {update.effective_user.id}")


# =========================================================
# FOTO
# =========================================================


async def receive_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    try:
        parsed = parse_caption(update.message.caption)

    except ValueError as exc:
        await update.message.reply_text(f"❌ {exc}")
        return

    activity = ACTIVITIES[parsed["activity"]]

    photo = update.message.photo[-1]

    telegram_file = await context.bot.get_file(photo.file_id)

    photo_bytes = await telegram_file.download_as_bytearray()

    status = f"⏳ Publicando {activity['emoji']} " f"{activity['name']}..."

    message = await update.message.reply_text(status)

    try:
        await publish_to_gymrats(
            photo=bytes(photo_bytes),
            width=photo.width,
            height=photo.height,
            activity_key=parsed["activity"],
            duration_minutes=parsed["duration_minutes"],
            distance=parsed["distance"],
        )

    except Exception as exc:
        print("ERRO:", repr(exc))

        await message.edit_text("❌ Não foi possível publicar.\n\n" f"{exc}")
        return

    details = f"✅ {activity['emoji']} " f"{activity['name']} publicada!"

    if parsed["duration_minutes"] is not None:
        details += f"\n⏱ {parsed['duration_minutes']} min"

    if parsed["distance"] is not None:
        details += f"\n📏 {parsed['distance']:.2f} km"

    if PUBLISH_TO_CHALLENGE:
        details += "\n🏆 Perfil + desafio"
    else:
        details += "\n👤 Somente perfil"

    await message.edit_text(details)


# =========================================================
# GYMRATS
# =========================================================


async def publish_to_gymrats(photo: bytes, width: int, height: int, activity_key: str, duration_minutes: int | None, distance: float | None):
    activity = ACTIVITIES[activity_key]

    if PUBLISH_TO_CHALLENGE:
        challenges = [CHALLENGE_ID]
    else:
        challenges = []

    now = datetime.now(timezone.utc)

    occurred_at = now.strftime("%Y-%m-%dT%H:%M:%S.%f")

    exif_datetime = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    async with httpx.AsyncClient(timeout=60.0) as client:

        # =================================================
        # 1. VALIDATE
        # =================================================

        validation_payload = {
            "title": "bye Mack",
            "profile": True,
            "description": None,
            "occurred_at": occurred_at,
            "challenges": challenges,
            "media": [
                {
                    "url": "hi mack",
                    "thumbnail_url": "ho mack",
                    "medium_type": "image/jpg",
                    "width": None,
                    "height": None,
                    "source": "camera",
                    "exif_datetime": exif_datetime,
                }
            ],
            "workout_activities": [],
            "timezone": "GMT",
        }

        response = await client.post(f"{BASE_URL}/workouts/validate", headers=gymrats_headers("3"), json=validation_payload)

        response.raise_for_status()

        validation = response.json()

        if not isinstance(validation, dict) or validation.get("status") != "success":
            raise RuntimeError(f"Validação recusada: {validation}")

        # =================================================
        # 2. GERAR URL DE UPLOAD
        # =================================================

        response = await client.post(f"{BASE_URL}/media_content", headers=gymrats_headers("2"), json={"content_type": "image/jpg"})

        response.raise_for_status()

        media_response = response.json()

        media_data = media_response.get("data")

        if not isinstance(media_data, dict):
            raise RuntimeError("Resposta inválida ao criar mídia.")

        upload_url = media_data.get("upload_url")

        read_url = media_data.get("eventual_read_url")

        if not upload_url or not read_url:
            raise RuntimeError("GymRats não retornou URLs da mídia.")

        # =================================================
        # 3. UPLOAD DA FOTO
        # =================================================

        response = await client.put(upload_url, headers=upload_headers(), content=photo)

        response.raise_for_status()

        # =================================================
        # 4. ATIVIDADE
        # =================================================

        workout_activity = {"start_time": occurred_at, "platform_activity_id": (activity["platform_activity_id"]), "challenge_activity_types": {}}

        if duration_minutes is not None:
            workout_activity["duration_millis"] = duration_minutes * 60 * 1000

        if distance is not None:
            workout_activity["distance"] = str(distance)

        # =================================================
        # 5. CRIAR WORKOUT
        # =================================================

        workout_payload = {
            "title": activity["name"],
            "description": None,
            "profile": True,
            "occurred_at": occurred_at,
            "challenges": challenges,
            "media": [
                {
                    "url": read_url,
                    "thumbnail_url": read_url,
                    "medium_type": "image/jpg",
                    "width": width,
                    "height": height,
                    "source": "camera",
                    "exif_datetime": exif_datetime,
                    "exif_data": {"offset_time": "Z"},
                }
            ],
            "workout_activities": [workout_activity],
            "timezone": "GMT",
        }

        response = await client.post(f"{BASE_URL}/workouts", headers=gymrats_headers("2"), json=workout_payload)

        response.raise_for_status()

        result = response.json()

        if not isinstance(result, dict) or result.get("status") != "success":
            raise RuntimeError(f"GymRats retornou erro: {result}")


# =========================================================
# MAIN
# =========================================================


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))

    app.add_handler(CommandHandler("checkin", checkin))

    app.add_handler(CommandHandler("cancelar", cancelar))

    app.add_handler(CommandHandler("meuid", meu_id))

    app.add_handler(MessageHandler(filters.PHOTO, receive_photo))

    print("GymRats Bot iniciado.")

    if PUBLISH_TO_CHALLENGE:
        print("Destino: perfil + desafio")
    else:
        print("Destino: somente perfil")

    app.run_polling()


if __name__ == "__main__":
    main()
