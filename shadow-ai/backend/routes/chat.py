from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.future import select
from sqlalchemy.orm import selectinload
from typing import List
from models.user import UserInDB
from models.chat import ChatMessageRequest
from models.orm import ChatSessionDB, MessageDB
from services.auth_service import get_current_user
from services.db import get_db, AsyncSessionLocal
from services.openai_service import generate_chat_response
from services.google_tts_service import GoogleTTSService
from datetime import datetime
from pydantic import BaseModel
import json

class TTSRequest(BaseModel):
    text: str
    lang: str = "en-US"

router = APIRouter()

@router.post("/tts")
async def text_to_speech(request: TTSRequest):
    """
    Neural TTS endpoint using Google Cloud.
    Returns base64 encoded MP3 audio.
    """
    try:
        audio_b64 = await GoogleTTSService.synthesize(request.text, request.lang)
        if audio_b64:
            return {"audioContent": audio_b64}
        else:
            raise HTTPException(status_code=500, detail="TTS synthesis failed or credentials missing.")
    except Exception as e:
        print(f"[ROUTE_ERROR]: TTS Failure: {str(e)}")
        raise HTTPException(status_code=500, detail=str(e))

from fastapi.responses import StreamingResponse
import asyncio

@router.post("/message")
async def send_message(
    request: ChatMessageRequest, 
    current_user: UserInDB = Depends(get_current_user),
    db: AsyncSession = Depends(get_db)
):
    # Allow guests if current_user is None
    user_id = current_user.id if current_user else "guest-user"

    # Check if session exists or create new
    if request.session_id:
        result = await db.execute(
            select(ChatSessionDB)
            .options(selectinload(ChatSessionDB.messages))
            .where(ChatSessionDB.id == request.session_id, ChatSessionDB.user_id == user_id)
        )
        chat_session = result.scalars().first()
        if not chat_session:
            raise HTTPException(status_code=404, detail="Chat session not found")
    else:
        title = request.message[:30] + "..." if len(request.message) > 30 else request.message
        chat_session = ChatSessionDB(
            user_id=user_id,
            title=title
        )
        db.add(chat_session)
        await db.flush()
        
    # Add user message
    user_msg = MessageDB(
        session_id=chat_session.id,
        role="user", 
        content=request.message
    )
    db.add(user_msg)
    await db.commit() # Commit user message first
    
    # Context retrieval
    if request.session_id:
        messages_context = [{"role": m.role, "content": m.content} for m in chat_session.messages[-9:]]
    else:
        messages_context = []
    messages_context.append({"role": "user", "content": request.message})
    
    # Generator for Streaming Response
    async def chat_generator():
        full_reply = ""
        try:
            async for chunk in generate_chat_response(messages_context, image_data=request.image_data, user_id=user_id):
                if chunk:
                    full_reply += chunk
                    yield f"data: {json.dumps({'chunk': chunk})}\n\n"
            
            # Save AI response once complete
            async with AsyncSessionLocal() as session:
                ai_msg = MessageDB(
                    session_id=chat_session.id,
                    role="assistant", 
                    content=full_reply
                )
                session.add(ai_msg)
                
                # Update session timestamp
                stmt = select(ChatSessionDB).where(ChatSessionDB.id == chat_session.id)
                res = await session.execute(stmt)
                db_session = res.scalars().first()
                if db_session:
                    db_session.updated_at = datetime.utcnow()
                
                await session.commit()
                
            yield f"data: {json.dumps({'session_id': chat_session.id, 'done': True})}\n\n"
        except Exception as e:
            print(f"[STREAM_ERROR]: {str(e)}")
            yield f"data: {json.dumps({'error': str(e)})}\n\n"

    return StreamingResponse(chat_generator(), media_type="text/event-stream")

@router.get("/sessions")
async def get_sessions(current_user: UserInDB = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    if not current_user:
        return []
        
    result = await db.execute(
        select(ChatSessionDB)
        .where(ChatSessionDB.user_id == current_user.id)
        .order_by(ChatSessionDB.updated_at.desc())
    )
    sessions = result.scalars().all()
    
    return [
        {
            "id": session.id,
            "title": session.title,
            "updated_at": session.updated_at
        } for session in sessions
    ]

@router.get("/sessions/{session_id}")
async def get_session_details(session_id: str, current_user: UserInDB = Depends(get_current_user), db: AsyncSession = Depends(get_db)):
    user_id = current_user.id if current_user else "guest-user"
    
    result = await db.execute(
        select(ChatSessionDB)
        .options(selectinload(ChatSessionDB.messages))
        .where(ChatSessionDB.id == session_id, ChatSessionDB.user_id == user_id)
    )
    session = result.scalars().first()
    
    if not session:
        raise HTTPException(status_code=404, detail="Chat session not found")
        
    return {
        "id": session.id,
        "title": session.title,
        "updated_at": session.updated_at,
        "messages": [
            {
                "role": msg.role,
                "content": msg.content,
                "timestamp": msg.timestamp
            } for msg in session.messages
        ]
    }
