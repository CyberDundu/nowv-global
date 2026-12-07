from datetime import datetime
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from urllib.parse import quote

from app.services.attachment_storage import MAX_ATTACHMENT_BYTES

from app.api.dependencies import (
    get_current_session,
    get_marketplace_product_service,
    get_messaging_service,
    require_trusted_origin,
)
from app.api.schemas import (
    CreateDirectConversationRequest,
    EditMessageRequest,
    MessageReactionRequest,
    SendMessageRequest,
    ShareProductMessageRequest,
    TypingStatusRequest,
)
from app.services.messaging import (
    ConversationNotFoundError,
    InvalidMessagingInputError,
    MessagingService,
    RecipientNotFoundError,
)


router = APIRouter(prefix="/messaging", tags=["Messaging"])


@router.get("/users")
def search_users(
    query: str = Query(min_length=2, max_length=24),
    limit: int = Query(default=20, ge=1, le=20),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        users = messaging.search_users(
            current_user_id=session.user_id,
            query=query,
            limit=limit,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"users": users}


@router.post("/conversations", status_code=201)
def create_direct_conversation(
    payload: CreateDirectConversationRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        conversation = messaging.create_or_get_direct_conversation(
            current_user_id=session.user_id,
            other_user_id=payload.other_user_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except RecipientNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Recipient not found.",
        ) from None

    return {"conversation": conversation}


@router.get("/conversations")
def list_conversations(
    limit: int = Query(default=50, ge=1, le=50),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        conversations = messaging.list_conversations(
            current_user_id=session.user_id,
            limit=limit,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return {"conversations": conversations}


@router.get("/incoming-messages")
def list_incoming_messages(
    after_created_at: datetime | None = Query(default=None),
    after_message_id: UUID | None = Query(default=None),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    if (after_created_at is None) != (after_message_id is None):
        raise HTTPException(
            status_code=422,
            detail="Both incoming message cursor values are required.",
        )

    try:
        result = messaging.list_incoming_messages(
            current_user_id=session.user_id,
            after_created_at=after_created_at,
            after_message_id=after_message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return result


@router.post(
    "/conversations/{conversation_id}/messages",
    status_code=201,
)
def send_message(
    conversation_id: str,
    payload: SendMessageRequest,
    background_tasks: BackgroundTasks,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        message = messaging.send_message(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            body=payload.body,
            **({"source_language": payload.source_language}
               if payload.source_language is not None else {}),
            **({"reply_to_message_id": payload.reply_to_message_id}
               if payload.reply_to_message_id is not None else {}),
            **(
                {"forwarded_from_message_id": payload.forwarded_from_message_id}
                if payload.forwarded_from_message_id is not None else {}
            ),
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None


    background_tasks.add_task(
        messaging.translate_text_message_after_save,
        message=message,
        conversation_id=conversation_id,
        sender_id=session.user_id,
        source_language=payload.source_language,
    )
    return {"message": message}


@router.post(
    "/conversations/{conversation_id}/product-shares",
    status_code=201,
)
def send_product_share_message(
    conversation_id: str,
    payload: ShareProductMessageRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
    marketplace_products=Depends(get_marketplace_product_service),
):
    try:
        message = messaging.send_product_share_message(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            product_id=payload.product_id,
            marketplace_product_service=marketplace_products,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Product sharing is temporarily unavailable.",
        ) from exc

    return {"message": message}


@router.post(
    "/conversations/{conversation_id}/attachments",
    status_code=201,
)
async def upload_attachment_message(
    conversation_id: str,
    attachment: UploadFile = File(...),
    caption: str | None = Form(default=None, max_length=2000),
    source_language: str | None = Form(
        default=None, min_length=1, max_length=50
    ),
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        content = await attachment.read(MAX_ATTACHMENT_BYTES + 1)
    finally:
        await attachment.close()

    if len(content) > MAX_ATTACHMENT_BYTES:
        raise HTTPException(
            status_code=413,
            detail="Attachment exceeds the 50 MB limit.",
        )

    try:
        message = messaging.send_attachment_message(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            filename=attachment.filename or "",
            content=content,
            caption=caption,
            **(
                {"source_language": source_language}
                if source_language is not None else {}
            ),
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Conversation not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Attachment messaging is temporarily unavailable.",
        ) from exc

    return {"message": message}


@router.get(
    "/conversations/{conversation_id}/messages/{message_id}/attachment"
)
def get_attachment(
    conversation_id: str,
    message_id: str,
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        content, mime_type, filename = messaging.get_attachment(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Attachment not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Attachment is unavailable."
        ) from exc

    from io import BytesIO

    return StreamingResponse(
        BytesIO(content),
        media_type=mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": (
                f"attachment; filename*=UTF-8''{quote(filename, safe='')}"
            ),
        },
    )


@router.post(
    "/conversations/{conversation_id}/voice",
    status_code=201,
)
async def upload_voice_message(
    conversation_id: str,
    background_tasks: BackgroundTasks,
    audio: UploadFile = File(...),
    duration_ms: int = Form(..., ge=1, le=180000),
    source_language: str | None = Form(
        default=None, min_length=1, max_length=50
    ),
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    allowed_types = {
        "audio/webm", "audio/ogg", "audio/mp4", "audio/mpeg", "audio/wav"
    }
    mime_type = audio.content_type
    if mime_type not in allowed_types:
        raise HTTPException(status_code=415, detail="Unsupported audio format.")

    try:
        content = await audio.read(10 * 1024 * 1024 + 1)
    finally:
        await audio.close()

    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=413, detail="Voice recording is too large.")
    if not content:
        raise HTTPException(status_code=422, detail="Voice recording is empty.")

    try:
        message = messaging.send_voice_message(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            mime_type=mime_type,
            duration_ms=duration_ms,
            content=content,
            **({"source_language": source_language}
               if source_language is not None else {}),
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Conversation not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Voice messaging is temporarily unavailable."
        ) from exc

    background_tasks.add_task(
        messaging.transcribe_voice_message_after_save,
        message=message,
        conversation_id=conversation_id,
        sender_id=session.user_id,
        source_language=source_language,
        mime_type=mime_type,
        content=content,
    )
    return {"message": message}


@router.get(
    "/conversations/{conversation_id}/messages/{message_id}/audio"
)
def get_voice_audio(
    conversation_id: str,
    message_id: str,
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        content, mime_type = messaging.get_voice_audio(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Voice message not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Voice recording is unavailable."
        ) from exc

    from io import BytesIO

    return StreamingResponse(
        BytesIO(content),
        media_type=mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get(
    "/conversations/{conversation_id}/messages/{message_id}/translated-text-audio"
)
def get_translated_text_audio(
    conversation_id: str,
    message_id: str,
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        content, mime_type = messaging.get_translated_text_audio(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Translated text audio not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Translated text audio is temporarily unavailable.",
        ) from exc

    from io import BytesIO

    return StreamingResponse(
        BytesIO(content),
        media_type=mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.get(
    "/conversations/{conversation_id}/messages/{message_id}/translated-audio"
)
def get_translated_voice_audio(
    conversation_id: str,
    message_id: str,
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        content, mime_type = messaging.get_translated_voice_audio(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Translated voice audio not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Translated voice audio is unavailable."
        ) from exc

    from io import BytesIO

    return StreamingResponse(
        BytesIO(content),
        media_type=mime_type,
        headers={
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "inline",
        },
    )


@router.patch(
    "/conversations/{conversation_id}/messages/{message_id}"
)
def edit_text_message(
    conversation_id: str,
    message_id: str,
    payload: EditMessageRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        message = messaging.edit_text_message(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
            body=payload.body,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Message not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Message editing is temporarily unavailable."
        ) from exc
    return {"message": message}


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}"
)
def delete_message(
    conversation_id: str,
    message_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        result = messaging.delete_message(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Message not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Message deletion is temporarily unavailable."
        ) from exc
    return {"message": result}


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}/me"
)
def hide_message_for_me(
    conversation_id: str,
    message_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        messaging.hide_message_for_me(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="Message not found.") from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Message visibility is temporarily unavailable.",
        ) from exc
    return {"hidden": True}


@router.delete("/conversations/{conversation_id}")
def hide_conversation_for_me(
    conversation_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        messaging.hide_conversation_for_me(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(status_code=404, detail="Conversation not found.") from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503,
            detail="Conversation visibility is temporarily unavailable.",
        ) from exc
    return {"hidden": True}


@router.post(
    "/conversations/{conversation_id}/messages/{message_id}/reactions"
)
def add_message_reaction(
    conversation_id: str,
    message_id: str,
    payload: MessageReactionRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        reaction = messaging.add_message_reaction(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
            emoji=payload.emoji,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Message not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Reaction update is temporarily unavailable."
        ) from exc
    # A duplicate reaction is idempotent; the repository returns None.
    return {"reaction": reaction}


@router.delete(
    "/conversations/{conversation_id}/messages/{message_id}/reactions"
)
def remove_message_reaction(
    conversation_id: str,
    message_id: str,
    payload: MessageReactionRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        removed = messaging.remove_message_reaction(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            message_id=message_id,
            emoji=payload.emoji,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404, detail="Message not found."
        ) from None
    except RuntimeError as exc:
        raise HTTPException(
            status_code=503, detail="Reaction update is temporarily unavailable."
        ) from exc
    return {"removed": removed}


@router.get("/conversations/{conversation_id}/messages")
def list_messages(
    conversation_id: str,
    offset: int = Query(default=0, ge=0, le=10000),
    limit: int = Query(default=50, ge=1, le=100),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        messages = messaging.list_messages(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            offset=offset,
            limit=limit,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None

    return {"messages": messages}


@router.get("/conversations/{conversation_id}/message-updates")
def list_message_updates(
    conversation_id: str,
    since: datetime = Query(...),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        result = messaging.list_message_updates(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
            since=since,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None

    return result


@router.post("/presence", status_code=204)
def record_presence(
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    messaging.record_presence(current_user_id=session.user_id)
    return Response(status_code=204)


@router.post(
    "/conversations/{conversation_id}/typing",
    status_code=204,
)
def set_conversation_typing(
    conversation_id: UUID,
    payload: TypingStatusRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        messaging.set_typing_status(
            current_user_id=session.user_id,
            conversation_id=str(conversation_id),
            is_typing=payload.is_typing,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None
    return Response(status_code=204)


@router.get("/conversations/{conversation_id}/typing")
def get_conversation_typing(
    conversation_id: UUID,
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        is_typing = messaging.get_peer_typing_status(
            current_user_id=session.user_id,
            conversation_id=str(conversation_id),
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None
    return {"is_typing": is_typing}


@router.post(
    "/conversations/{conversation_id}/read",
    status_code=204,
)
def mark_conversation_read(
    conversation_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    messaging: MessagingService = Depends(get_messaging_service),
):
    try:
        messaging.mark_conversation_read(
            current_user_id=session.user_id,
            conversation_id=conversation_id,
        )
    except InvalidMessagingInputError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ConversationNotFoundError:
        raise HTTPException(
            status_code=404,
            detail="Conversation not found.",
        ) from None
    return Response(status_code=204)
