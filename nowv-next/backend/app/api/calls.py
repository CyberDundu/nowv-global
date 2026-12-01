from fastapi import APIRouter, Depends, HTTPException
from uuid import UUID

from app.api.dependencies import (
    get_calling_service,
    get_current_session,
    require_trusted_origin,
)
from app.api.schemas import CreateCallRequest
from app.services.calling import (
    CallConflictError,
    CallNotFoundError,
    CallServiceUnavailableError,
    CallingConfigurationError,
    CallingService,
    InvalidCallRequestError,
    InvalidCallTokenInputError,
)


router = APIRouter(prefix="/calls", tags=["Calls"])


def _raise_call_http_error(exc: Exception) -> None:
    if isinstance(exc, (InvalidCallRequestError, InvalidCallTokenInputError)):
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if isinstance(exc, CallNotFoundError):
        raise HTTPException(status_code=404, detail="Call not found.") from exc
    if isinstance(exc, CallConflictError):
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if isinstance(exc, (CallingConfigurationError, CallServiceUnavailableError)):
        raise HTTPException(
            status_code=503,
            detail="Calling service is temporarily unavailable.",
        ) from exc
    raise exc


@router.post("", status_code=201)
def create_call(
    payload: CreateCallRequest,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    try:
        call = calling.create_call(
            current_user_id=session.user_id,
            conversation_id=payload.conversation_id,
            call_type=payload.call_type,
        )
    except (
        InvalidCallRequestError,
        InvalidCallTokenInputError,
        CallNotFoundError,
        CallConflictError,
        CallingConfigurationError,
        CallServiceUnavailableError,
    ) as exc:
        _raise_call_http_error(exc)
    return {"call": call}


@router.get("/incoming")
def list_incoming_calls(
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    try:
        calls = calling.list_incoming_calls(current_user_id=session.user_id)
    except (
        InvalidCallRequestError,
        CallNotFoundError,
        CallConflictError,
        CallingConfigurationError,
        CallServiceUnavailableError,
    ) as exc:
        _raise_call_http_error(exc)
    return {"calls": calls}


@router.get("/conversations/{conversation_id}")
def list_conversation_calls(
    conversation_id: UUID,
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    try:
        calls = calling.list_conversation_calls(
            current_user_id=session.user_id,
            conversation_id=str(conversation_id),
        )
    except (
        InvalidCallRequestError,
        CallNotFoundError,
        CallConflictError,
        CallingConfigurationError,
        CallServiceUnavailableError,
    ) as exc:
        _raise_call_http_error(exc)
    return {"calls": calls}


@router.get("/{call_id}")
def get_call(
    call_id: str,
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    try:
        call = calling.get_call(
            current_user_id=session.user_id,
            call_id=call_id,
        )
    except (
        InvalidCallRequestError,
        CallNotFoundError,
        CallConflictError,
        CallingConfigurationError,
        CallServiceUnavailableError,
    ) as exc:
        _raise_call_http_error(exc)
    return {"call": call}


@router.post("/{call_id}/token")
def issue_call_token(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    try:
        access = calling.issue_token(
            current_user_id=session.user_id,
            call_id=call_id,
        )
    except (
        InvalidCallRequestError,
        InvalidCallTokenInputError,
        CallNotFoundError,
        CallConflictError,
        CallingConfigurationError,
        CallServiceUnavailableError,
    ) as exc:
        _raise_call_http_error(exc)
    return {"access": access}


async def _transition(
    *,
    action: str,
    call_id: str,
    current_user_id: str,
    calling: CallingService,
) -> dict:
    try:
        call = await calling.transition_call(
            current_user_id=current_user_id,
            call_id=call_id,
            action=action,
        )
    except (
        InvalidCallRequestError,
        InvalidCallTokenInputError,
        CallNotFoundError,
        CallConflictError,
        CallingConfigurationError,
        CallServiceUnavailableError,
    ) as exc:
        _raise_call_http_error(exc)
    return {"call": call}


@router.post("/{call_id}/accept")
async def accept_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    return await _transition(
        action="accept",
        call_id=call_id,
        current_user_id=session.user_id,
        calling=calling,
    )


@router.post("/{call_id}/reject")
async def reject_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    return await _transition(
        action="reject",
        call_id=call_id,
        current_user_id=session.user_id,
        calling=calling,
    )


@router.post("/{call_id}/cancel")
async def cancel_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    return await _transition(
        action="cancel",
        call_id=call_id,
        current_user_id=session.user_id,
        calling=calling,
    )


@router.post("/{call_id}/end")
async def end_call(
    call_id: str,
    _: None = Depends(require_trusted_origin),
    session=Depends(get_current_session),
    calling: CallingService = Depends(get_calling_service),
):
    return await _transition(
        action="end",
        call_id=call_id,
        current_user_id=session.user_id,
        calling=calling,
    )
