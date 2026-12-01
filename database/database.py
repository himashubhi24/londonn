import motor.motor_asyncio

from config import DB_URI, DB_NAME, LEGACY_DB_CHANNEL_IDS

dbclient = motor.motor_asyncio.AsyncIOMotorClient(
    DB_URI, maxPoolSize=30, minPoolSize=1, serverSelectionTimeoutMS=5000
)
database = dbclient[DB_NAME]
user_data = database["users"]
file_data = database["channel_files"]
USER_CACHE = set()
FILE_RAM_CACHE = {}

async def present_user(user_id: int):
    if user_id in USER_CACHE:
        return True
    found = await user_data.find_one({"_id": user_id}, {"_id": 1})
    if found:
        USER_CACHE.add(user_id)
        return True
    return False

async def add_user(user_id: int):
    USER_CACHE.add(user_id)
    await user_data.update_one({"_id": user_id}, {"$setOnInsert": {"_id": user_id}}, upsert=True)

async def full_userbase():
    return [doc["_id"] async for doc in user_data.find({}, {"_id": 1})]

async def del_user(user_id: int):
    USER_CACHE.discard(user_id)
    await user_data.delete_one({"_id": user_id})

def _channel_file_key(message_id: int, channel_id=None):
    return int(message_id) if channel_id is None else f"{int(channel_id)}:{int(message_id)}"

async def get_cached_file(message_id: int, channel_id=None):
    key = _channel_file_key(message_id, channel_id)
    if key in FILE_RAM_CACHE: return FILE_RAM_CACHE[key]
    doc = await file_data.find_one({"_id": key})
    if not doc and channel_id is not None and int(channel_id) in LEGACY_DB_CHANNEL_IDS:
        legacy_key = int(message_id)
        if legacy_key in FILE_RAM_CACHE: return FILE_RAM_CACHE[legacy_key]
        doc = await file_data.find_one({"_id": legacy_key})
        if doc: FILE_RAM_CACHE[legacy_key] = doc
    if doc: FILE_RAM_CACHE[key] = doc
    return doc

async def save_cached_file(message_id: int, file_id: str, media_type: str, caption: str = "", channel_id=None):
    key = _channel_file_key(message_id, channel_id)
    doc = {"_id": key, "message_id": int(message_id), "channel_id": int(channel_id) if channel_id is not None else None, "file_id": file_id, "media_type": media_type, "caption": caption or ""}
    FILE_RAM_CACHE[key] = doc
    await file_data.update_one({"_id": key}, {"$set": doc}, upsert=True)
