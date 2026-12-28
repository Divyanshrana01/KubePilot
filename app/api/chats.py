from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, StringConstraints

from app.middleware.auth import User, get_current_user
from app.services.chat_history import delete_chat, list_chats, load_chat, rename_chat

router = APIRouter(tags=["chats"])


class RenameRequest(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]


#the same answer for a missing chat and someone else's, so ids can't be probed
def _found(result):
    if not result:
        raise HTTPException(status_code=404, detail="Chat not found")
    return result


@router.get("/chats")
def chats(user: User = Depends(get_current_user)) -> list[dict]:
    return list_chats(user.id)


@router.get("/chats/{chat_id}")
def chat(chat_id: UUID, user: User = Depends(get_current_user)) -> list[dict]:
    return _found(load_chat(chat_id, user.id))


@router.patch("/chats/{chat_id}", status_code=204)
def rename(chat_id: UUID, body: RenameRequest, user: User = Depends(get_current_user)) -> None:
    _found(rename_chat(chat_id, user.id, body.title))


@router.delete("/chats/{chat_id}", status_code=204)
def delete(chat_id: UUID, user: User = Depends(get_current_user)) -> None:
    _found(delete_chat(chat_id, user.id))
