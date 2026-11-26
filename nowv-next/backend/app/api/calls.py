from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile

from app.api.dependencies import (
    get_calls_service,
    get_current_session,
    require_trusted_origin,
)
from app.api.schemas import CreateAudioCallRequest, SendCallSignalRequest
from app.services.calls import (
    CallForbiddenError,
    CallNotFoundError,
    CallStateConflictError,
    CallsService,
    InvalidCallInputError,
)


router = APIRouter(prefix="/calls", tags=["Live Audio Calls"])


def _raise_call_error(exc: Exception) -> None:
    if isinstance(exc, InvalidCallInputError):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, CallNotFoundError):
        raise HTTPException(status_code=404, detail="Call not found.") from None
    if isinstance(exc, CallForbiddenError):
        raise HTTPException(
            status_code=403,
            detail="You are not authorized to perform this call action.",
        ) from None
    if isinstance(exc, CallStateConflictError):
        raise HTTPException(
            status_code=409,
            detail="The call is no longer in a state that permits this action.",
        ) from None
    if isinstance(exc, RuntimeError):
        raise HTTPException(
            status_code=503,
            detail="The call service is temporarily unavailable.",
        ) from exc
    raise exc


@router.post("", status_code=201)
def create_call(
    payload: CreateAudioCallRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    try:
        call = service.create_call(
            conversation_id=payload.conversation_id,
            caller_id=session.user_id,
            callee_id=payload.callee_id,
        )
        return {"call": call}
    except Exception as exc:
        _raise_call_error(exc)


@router.get("/incoming")
def list_incoming_calls(
    limit: int = Query(default=20, ge=1, le=20),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    try:
        calls = service.list_incoming_calls(
            callee_id=session.user_id,
            limit=limit,
        )
        return {"calls": calls}
    except Exception as exc:
        _raise_call_error(exc)


@router.get("/{call_id}")
def get_call(
    call_id: str,
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    try:
        return {
            "call": service.get_call(
                call_id=call_id,
                user_id=session.user_id,
            )
        }
    except Exception as exc:
        _raise_call_error(exc)


def _transition(
    call_id: str,
    action: str,
    user_id: str,
    service: CallsService,
):
    try:
        return {
            "result": service.transition_call(
                call_id=call_id,
                actor_id=user_id,
                action=action,
            )
        }
    except Exception as exc:
        _raise_call_error(exc)


@router.post("/{call_id}/accept")
def accept_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    return _transition(call_id, "accept", session.user_id, service)


@router.post("/{call_id}/reject")
def reject_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    return _transition(call_id, "reject", session.user_id, service)


@router.post("/{call_id}/cancel")
def cancel_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    return _transition(call_id, "cancel", session.user_id, service)


@router.post("/{call_id}/end")
def end_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    return _transition(call_id, "end", session.user_id, service)


@router.post("/{call_id}/signals", status_code=201)
def send_signal(
    call_id: str,
    payload: SendCallSignalRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    try:
        signal_id = service.send_signal(
            call_id=call_id,
            sender_id=session.user_id,
            signal_type=payload.signal_type,
            payload=payload.payload,
        )
        if signal_id is None:
            raise HTTPException(
                status_code=410,
                detail="The call has expired.",
            )
        return {"signal_id": signal_id}
    except HTTPException:
        raise
    except Exception as exc:
        _raise_call_error(exc)


@router.post("/{call_id}/interpret")
def interpret_audio_segment(
    call_id: str,
    audio: UploadFile = File(...),
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    try:
        audio_bytes = audio.file.read(
            CallsService.MAX_INTERPRET_AUDIO_BYTES + 1
        )
        result = service.interpret_audio_segment(
            call_id=call_id,
            speaker_id=session.user_id,
            audio_bytes=audio_bytes,
            mime_type=audio.content_type or "",
        )
        return result
    except Exception as exc:
        _raise_call_error(exc)


@router.get("/{call_id}/signals")
def list_signals(
    call_id: str,
    after_signal_id: int = Query(default=0, ge=0),
    session=Depends(get_current_session),
    service: CallsService = Depends(get_calls_service),
):
    try:
        signals = service.list_signals(
            call_id=call_id,
            recipient_id=session.user_id,
            after_signal_id=after_signal_id,
        )
        return {"signals": signals}
    except Exception as exc:
        _raise_call_error(exc)
