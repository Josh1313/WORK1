from fastapi import APIRouter, HTTPException
from typing import Optional
import logging
from datetime import datetime


from ...schema.chat import ChatRequest, ChatResponse, ChatHistory
from ...services.chat import ChatService
from ...services.storage import StorageService

router = APIRouter()
logger = logging.getLogger(__name__)

@router.post("/query", response_model=ChatResponse)
async def chat_query(request: ChatRequest):
    """Process a chat query about a dataset"""
    try:
        # Load dataset
        storage = StorageService()
        df = await storage.load_dataset(request.dataset_id)
        
        if df is None:
            raise HTTPException(404, "Dataset not found")
        
        # Process query
        history = await storage.get_chat_history(request.dataset_id)
        pending_operation = await storage.get_pending_operation(request.dataset_id)
        await storage.save_chat_message(request.dataset_id, "user", request.query)
        chat_service = ChatService()
        workspace_response = await chat_service.process_query_workspace(
            df=df,
            query=request.query,
            dataset_id=request.dataset_id,
            storage=storage,
            context=request.context,
            pending_operation=pending_operation,
            conversation_history=history
        )
        response = workspace_response["response"]
        
        await storage.save_chat_message(request.dataset_id, "assistant", response)
        await storage.set_pending_operation(
            request.dataset_id,
            workspace_response.get("pending_operation")
        )

        return ChatResponse(
            response=response,
            dataset_id=request.dataset_id,
            timestamp=datetime.now(),
            metrics=workspace_response.get("metrics"),
            derived_dataset=workspace_response.get("derived_dataset"),
            suggested_actions=workspace_response.get("suggested_actions")
        )
        
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Chat query error: {str(e)}")
        raise HTTPException(500, f"Error processing query: {str(e)}")


@router.get("/history/{dataset_id}", response_model=ChatHistory)
async def get_chat_history(dataset_id: str):
    """Get chat history for a dataset"""
    storage = StorageService()
    history = await storage.get_chat_history(dataset_id)
    
    return ChatHistory(
        dataset_id=dataset_id,
        messages=history
    )

@router.delete("/history/{dataset_id}")
async def clear_chat_history(dataset_id: str):
    """Clear chat history for a dataset"""
    storage = StorageService()
    await storage.clear_chat_history(dataset_id)
    
    return {"message": "Chat history cleared"}
