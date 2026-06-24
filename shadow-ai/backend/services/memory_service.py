from sqlalchemy import select, or_
from models.orm import MessageDB, ChatSessionDB
from services.db import AsyncSessionLocal
import re

class MemoryService:
    @staticmethod
    async def get_relevant_context(user_id: str, query: str, limit: int = 3):
        """
        Retrieve relevant data points from the Neural Archive.
        """
        if not user_id:
            return []
            
        async with AsyncSessionLocal() as session:
            # Extract tactical keywords (4+ chars to reduce noise)
            keywords = [re.sub(r'[^a-zA-Z0-9]', '', word) for word in query.split() if len(word) > 4]
            if not keywords:
                return []
            
            # Optimization: Limit search to last 50 messages to ensure speed
            conditions = [MessageDB.content.contains(k) for k in keywords]
            stmt = select(MessageDB.content).join(ChatSessionDB).filter(
                ChatSessionDB.user_id == user_id,
                or_(*conditions)
            ).order_by(MessageDB.timestamp.desc()).limit(limit)
            
            result = await session.execute(stmt)
            contexts = result.scalars().all()
            return list(set(contexts)) # Unique data points only
