import os
from datetime import datetime, timezone

import httpx
from dotenv import load_dotenv
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import Application, CallbackQueryHandler, CommandHandler, ContextTypes, MessageHandler, filters

load_dotenv()

TELEGRAM_BOT_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_ALLOWED_USER_ID = int(os.environ["TELEGRAM_ALLOWED_USER_ID"])

BASE_URL = os.getenv("BASE_URL", "https://www.gymrats.app/api")
AUTHORIZATION = os.environ["AUTHORIZATION"]
X_SIGNATURE = os.environ["X_SIGNATURE"]
RAT_APP_VERSION = os.environ["RAT_APP_VERSION"]
RAT_APP_PLATFORM = os.environ["RAT_APP_PLATFORM"]
RAT_TIMEZONE = os.getenv("RAT_TIMEZONE", "GMT")


ACTIVITIES = {
    "strength": {"name": "Musculação", "emoji": "💪", "platform_activity_id": 56, "needs_duration": True, "needs_distance": False},
    "running": {"name": "Corrida", "emoji": "🏃", "platform_activity_id": 55, "needs_duration": True, "needs_distance": True},
    "walking": {"name": "Caminhada", "emoji": "🚶", "platform_activity_id": 1, "needs_duration": True, "needs_distance": True},
    "food": {"name": "Alimentação saudável", "emoji": "🥗", "platform_activity_id": 102, "needs_duration": False, "needs_distance": False},
}


def is_allowed(update: Update) -> bool:
    return update.effective_user is not None and update.effective_user.id == TELEGRAM_ALLOWED_USER_ID


def reset(context: ContextTypes.DEFAULT_TYPE):
    context.user_data.clear()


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


def activity_keyboard():
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("💪 Musculação", callback_data="activity:strength"),
                InlineKeyboardButton("🏃 Corrida", callback_data="activity:running"),
            ],
            [
                InlineKeyboardButton("🚶 Caminhada", callback_data="activity:walking"),
                InlineKeyboardButton("🥗 Alimentação", callback_data="activity:food"),
            ],
            [InlineKeyboardButton("❌ Cancelar", callback_data="cancel")],
        ]
    )


def confirmation_keyboard():
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton("✅ Publicar", callback_data="publish"), InlineKeyboardButton("❌ Cancelar", callback_data="cancel")]]
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    await update.message.reply_text("GymRats Bot ✅\n\n" "Envie uma foto para iniciar um check-in.")


async def checkin(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    reset(context)
    context.user_data["state"] = "photo"

    await update.message.reply_text("📷 Envie a foto do check-in.")


async def cancelar(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    reset(context)

    await update.message.reply_text("Check-in cancelado.")


async def meu_id(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    await update.message.reply_text(f"Seu user_id é: {update.effective_user.id}")


async def receive_photo(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    # Enviar uma foto já inicia um novo check-in.
    reset(context)

    photo = update.message.photo[-1]

    telegram_file = await context.bot.get_file(photo.file_id)

    photo_bytes = await telegram_file.download_as_bytearray()

    context.user_data["photo"] = bytes(photo_bytes)
    context.user_data["width"] = photo.width
    context.user_data["height"] = photo.height
    context.user_data["state"] = "activity"

    await update.message.reply_text("📷 Foto recebida!\n\n" "Qual é a categoria?", reply_markup=activity_keyboard())


async def activity_selected(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    query = update.callback_query
    await query.answer()

    if context.user_data.get("state") != "activity":
        return

    activity_key = query.data.split(":", 1)[1]

    if activity_key not in ACTIVITIES:
        return

    activity = ACTIVITIES[activity_key]

    context.user_data["activity"] = activity_key

    if not activity["needs_duration"]:
        context.user_data["duration_minutes"] = None
        context.user_data["distance"] = None
        context.user_data["state"] = "confirmation"

        await query.edit_message_text(confirmation_text(context), reply_markup=confirmation_keyboard())
        return

    context.user_data["state"] = "duration"

    await query.edit_message_text(f"{activity['emoji']} {activity['name']}\n\n" "⏱ Quantos minutos durou?\n" "Exemplo: 45")


async def receive_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    state = context.user_data.get("state")

    if state == "duration":
        await handle_duration(update, context)

    elif state == "distance":
        await handle_distance(update, context)


async def handle_duration(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        minutes = int(update.message.text.strip())

        if minutes <= 0 or minutes > 1440:
            raise ValueError

    except ValueError:
        await update.message.reply_text("Informe a duração em minutos.\n" "Exemplo: 45")
        return

    context.user_data["duration_minutes"] = minutes

    activity = ACTIVITIES[context.user_data["activity"]]

    if activity["needs_distance"]:
        context.user_data["state"] = "distance"

        await update.message.reply_text("📏 Qual foi a distância em km?\n" "Exemplo: 5.2")
        return

    context.user_data["distance"] = None
    context.user_data["state"] = "confirmation"

    await update.message.reply_text(confirmation_text(context), reply_markup=confirmation_keyboard())


async def handle_distance(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        value = update.message.text.strip().replace(",", ".")

        distance = float(value)

        if distance <= 0 or distance > 1000:
            raise ValueError

    except ValueError:
        await update.message.reply_text("Informe a distância em km.\n" "Exemplo: 5.2")
        return

    context.user_data["distance"] = distance
    context.user_data["state"] = "confirmation"

    await update.message.reply_text(confirmation_text(context), reply_markup=confirmation_keyboard())


def confirmation_text(context: ContextTypes.DEFAULT_TYPE) -> str:
    activity = ACTIVITIES[context.user_data["activity"]]

    minutes = context.user_data.get("duration_minutes")

    distance = context.user_data.get("distance")

    text = "Confirmar check-in?\n\n" f"{activity['emoji']} {activity['name']}\n"

    if minutes is not None:
        text += f"⏱ {minutes} minutos\n"

    if distance is not None:
        text += f"📏 {distance:.2f} km\n"

    text += "\n📷 Foto recebida\n" "👤 Somente no meu perfil"

    return text


async def action_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not is_allowed(update):
        return

    query = update.callback_query
    await query.answer()

    if query.data == "cancel":
        reset(context)

        await query.edit_message_text("Check-in cancelado.")
        return

    if query.data != "publish":
        return

    if context.user_data.get("state") != "confirmation":
        return

    await query.edit_message_text("⏳ Publicando no GymRats...")

    try:
        await publish_to_gymrats(context)

    except Exception as exc:
        print("ERRO:", repr(exc))

        await query.edit_message_text("❌ Não foi possível publicar.\n\n" f"{exc}")
        return

    reset(context)

    await query.edit_message_text("✅ Check-in publicado!")


async def publish_to_gymrats(context: ContextTypes.DEFAULT_TYPE):
    activity = ACTIVITIES[context.user_data["activity"]]

    now = datetime.now(timezone.utc)

    occurred_at = now.strftime("%Y-%m-%dT%H:%M:%S.%f")

    exif_datetime = now.strftime("%Y-%m-%dT%H:%M:%S.%fZ")

    photo = context.user_data["photo"]

    async with httpx.AsyncClient(timeout=60.0) as client:

        # =================================================
        # 1. VALIDATE
        #
        # Igual ao app:
        # - atividade ainda vazia
        # - mídia temporária
        # - API v3
        # =================================================

        validation_payload = {
            "title": "bye Mack",
            "profile": True,
            "description": None,
            "occurred_at": occurred_at,
            "challenges": [],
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

        print("VALIDATE:", validation)

        if not isinstance(validation, dict) or validation.get("status") != "success":
            raise RuntimeError(f"Validação recusada: {validation}")

        # =================================================
        # 2. MEDIA CONTENT
        # =================================================

        response = await client.post(f"{BASE_URL}/media_content", headers=gymrats_headers("2"), json={"content_type": "image/jpg"})

        response.raise_for_status()

        media_response = response.json()

        media_data = media_response.get("data")

        if not isinstance(media_data, dict):
            raise RuntimeError(f"Resposta de mídia inválida: " f"{media_response}")

        upload_url = media_data.get("upload_url")

        read_url = media_data.get("eventual_read_url")

        if not upload_url or not read_url:
            raise RuntimeError("GymRats não retornou URLs da mídia.")

        print("MEDIA CONTENT: URL de upload recebida")

        # =================================================
        # 3. UPLOAD DA FOTO
        # =================================================

        response = await client.put(upload_url, headers=upload_headers(), content=photo)

        response.raise_for_status()

        print("UPLOAD: OK")

        # =================================================
        # 4. ATIVIDADE REAL
        # =================================================

        workout_activity = {"start_time": occurred_at, "platform_activity_id": (activity["platform_activity_id"]), "challenge_activity_types": {}}

        minutes = context.user_data.get("duration_minutes")

        if minutes is not None:
            workout_activity["duration_millis"] = minutes * 60 * 1000

        distance = context.user_data.get("distance")

        if distance is not None:
            workout_activity["distance"] = str(distance)

        # =================================================
        # 5. WORKOUT FINAL
        #
        # API v2, igual ao app.
        # =================================================

        workout_payload = {
            "title": activity["name"],
            "description": None,
            "profile": True,
            "occurred_at": occurred_at,
            "challenges": [],
            "media": [
                {
                    "url": read_url,
                    "thumbnail_url": read_url,
                    "medium_type": "image/jpg",
                    "width": context.user_data.get("width"),
                    "height": context.user_data.get("height"),
                    "source": "camera",
                    "exif_datetime": exif_datetime,
                    "exif_data": {"offset_time": "Z"},
                }
            ],
            "workout_activities": [workout_activity],
            "timezone": "GMT",
        }

        print(
            "PUBLICANDO:",
            {
                "activity": activity["name"],
                "platform_activity_id": activity["platform_activity_id"],
                "duration": minutes,
                "distance": distance,
                "profile": True,
                "challenges": [],
            },
        )

        response = await client.post(f"{BASE_URL}/workouts", headers=gymrats_headers("2"), json=workout_payload)

        response.raise_for_status()

        result = response.json()

        print("WORKOUT:", result)

        if not isinstance(result, dict) or result.get("status") != "success":
            raise RuntimeError(f"GymRats retornou erro: {result}")


def main():
    app = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))

    app.add_handler(CommandHandler("checkin", checkin))

    app.add_handler(CommandHandler("cancelar", cancelar))

    app.add_handler(CommandHandler("meuid", meu_id))

    app.add_handler(CallbackQueryHandler(activity_selected, pattern=r"^activity:"))

    app.add_handler(CallbackQueryHandler(action_callback, pattern=r"^(publish|cancel)$"))

    app.add_handler(MessageHandler(filters.PHOTO, receive_photo))

    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, receive_text))

    print("GymRats Bot iniciado.")

    app.run_polling()


if __name__ == "__main__":
    main()
