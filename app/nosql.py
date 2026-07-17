import json
import os
from datetime import datetime
from typing import Optional, List, Dict, Any
from motor.motor_asyncio import AsyncIOMotorClient
from app.config import settings

class JSONFileStore:
    def __init__(self, file_path: str = "./data/nosql_store.json"):
        self.file_path = file_path
        self._ensure_dir()
        
    def _ensure_dir(self):
        directory = os.path.dirname(self.file_path)
        if directory and not os.path.exists(directory):
            os.makedirs(directory, exist_ok=True)
        if not os.path.exists(self.file_path):
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump({}, f)
                
    def _read(self) -> Dict[str, Any]:
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return {}
            
    def _write(self, data: Dict[str, Any]):
        with open(self.file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)

    async def save_generation(self, selection_id: str, nodes: List[Dict[str, Any]], test_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
        data = self._read()
        doc = {
            "selection_id": selection_id,
            "nodes": nodes,
            "test_cases": test_cases,
            "created_at": datetime.utcnow().isoformat()
        }
        data[selection_id] = doc
        self._write(data)
        return doc

    async def get_generation(self, selection_id: str) -> Optional[Dict[str, Any]]:
        data = self._read()
        return data.get(selection_id)

    async def get_generations_by_node_id(self, node_id: str) -> List[Dict[str, Any]]:
        data = self._read()
        results = []
        for gen in data.values():
            for node in gen.get("nodes", []):
                if node.get("node_id") == node_id or node.get("logical_node_id") == node_id:
                    results.append(gen)
                    break
        return results


class MongoDBStore:
    def __init__(self, uri: str):
        self.client = AsyncIOMotorClient(uri, serverSelectionTimeoutMS=2000)
        self.db = self.client.get_database("tri9t_ai")
        self.collection = self.db.get_collection("generations")

    async def save_generation(self, selection_id: str, nodes: List[Dict[str, Any]], test_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
        doc = {
            "selection_id": selection_id,
            "nodes": nodes,
            "test_cases": test_cases,
            "created_at": datetime.utcnow().isoformat()
        }
        await self.collection.replace_one(
            {"selection_id": selection_id},
            doc,
            upsert=True
        )
        return doc

    async def get_generation(self, selection_id: str) -> Optional[Dict[str, Any]]:
        doc = await self.collection.find_one({"selection_id": selection_id})
        if doc:
            doc.pop("_id", None)
        return doc

    async def get_generations_by_node_id(self, node_id: str) -> List[Dict[str, Any]]:
        cursor = self.collection.find({
            "$or": [
                {"nodes.node_id": node_id},
                {"nodes.logical_node_id": node_id}
            ]
        })
        results = []
        async for doc in cursor:
            doc.pop("_id", None)
            results.append(doc)
        return results


class FallbackStore:
    """
    Self-healing NoSQL store. If MongoDB URI is supplied, it attempts to use it.
    If the connection, authentication, or query fails at runtime, it gracefully
    falls back to the local persistent JSON file store, ensuring the system never crashes.
    """
    def __init__(self, uri: Optional[str]):
        self.local_store = JSONFileStore()
        self.mongo_store = None
        if uri:
            try:
                self.mongo_store = MongoDBStore(uri)
                print("NoSQL Layer initialized with MongoDB.")
            except Exception as e:
                print(f"Warning: MongoDB init failed, using JSON fallback. Error: {e}")
                
    async def save_generation(self, selection_id: str, nodes: List[Dict[str, Any]], test_cases: List[Dict[str, Any]]) -> Dict[str, Any]:
        if self.mongo_store:
            try:
                # Verify connection or execute write
                return await self.mongo_store.save_generation(selection_id, nodes, test_cases)
            except Exception as e:
                print(f"Warning: MongoDB write failed, falling back to local JSON store. Error: {e}")
        return await self.local_store.save_generation(selection_id, nodes, test_cases)

    async def get_generation(self, selection_id: str) -> Optional[Dict[str, Any]]:
        if self.mongo_store:
            try:
                return await self.mongo_store.get_generation(selection_id)
            except Exception as e:
                print(f"Warning: MongoDB read failed, falling back to local JSON store. Error: {e}")
        return await self.local_store.get_generation(selection_id)

    async def get_generations_by_node_id(self, node_id: str) -> List[Dict[str, Any]]:
        if self.mongo_store:
            try:
                return await self.mongo_store.get_generations_by_node_id(node_id)
            except Exception as e:
                print(f"Warning: MongoDB query failed, falling back to local JSON store. Error: {e}")
        return await self.local_store.get_generations_by_node_id(node_id)


# Instantiate the NoSQL store
nosql_store = FallbackStore(settings.MONGO_URI)
