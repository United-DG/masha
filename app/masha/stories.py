import asyncio
import base64
import io
import os
import random
import shutil
import time

from aiogram.types import BufferedInputFile, InputStoryContentPhoto
from PIL import Image, ImageFilter, ImageOps

from . import config, db, llm

IMAGE_EXTS = (".jpg", ".jpeg", ".png", ".webp")
story_lock = asyncio.Lock()
_bot = None
_notify = None


def bind(bot, notify):
    global _bot, _notify
    _bot, _notify = bot, notify


def make_story_jpeg(raw: bytes) -> bytes:
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    size = (1080, 1920)
    canvas = ImageOps.fit(img, size).filter(ImageFilter.GaussianBlur(40))
    fg = ImageOps.contain(img, size)
    canvas.paste(fg, ((size[0] - fg.width) // 2, (size[1] - fg.height) // 2))
    for quality in (90, 80, 70):
        buf = io.BytesIO()
        canvas.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() < 9_500_000:
            break
    return buf.getvalue()


def make_vision_b64(raw: bytes) -> str:
    img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    img.thumbnail((1024, 1024))
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=80)
    return base64.b64encode(buf.getvalue()).decode()


async def caption_for(raw: bytes) -> str:
    b64 = await asyncio.to_thread(make_vision_b64, raw)
    messages = [
        {"role": "system", "content": config.persona("story.md")},
        {"role": "user", "content": [
            {"type": "text", "text": "Write the story caption for this image."},
            {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}"}},
        ]},
    ]
    caption = await llm.chat_text(config.VISION_MODEL, messages,
                                  max_tokens=1000, temperature=0.9)
    return caption[:2000]


def list_images():
    os.makedirs(config.POSTED_DIR, exist_ok=True)
    return [os.path.join(config.STORIES_DIR, f)
            for f in os.listdir(config.STORIES_DIR)
            if f.lower().endswith(IMAGE_EXTS)
            and os.path.isfile(os.path.join(config.STORIES_DIR, f))]


def move_to_posted(path):
    dest = os.path.join(config.POSTED_DIR, os.path.basename(path))
    if os.path.exists(dest):
        name, ext = os.path.splitext(os.path.basename(path))
        dest = os.path.join(config.POSTED_DIR, f"{name}_{int(time.time())}{ext}")
    shutil.move(path, dest)


def current_connection_id():
    return db.get_setting("business_connection_id") or \
        (os.getenv("BUSINESS_CONNECTION_ID") or "").strip() or None


async def resolve_connection_id():
    candidates = []
    for cid in (db.get_setting("business_connection_id"),
                (os.getenv("BUSINESS_CONNECTION_ID") or "").strip()):
        if cid and cid not in candidates:
            candidates.append(cid)
    if not candidates:
        print("Business connection: none saved", flush=True)
        return None
    for cid in candidates:
        try:
            info = await _bot.get_business_connection(business_connection_id=cid)
        except Exception as e:
            print(f"Business connection verify failed: {e}", flush=True)
            continue
        if info.is_enabled:
            db.set_setting("business_connection_id", cid)
            can = getattr(info.rights, "can_manage_stories", None)
            print(f"Business connection verified, can_manage_stories={can}", flush=True)
            return cid
    fallback = candidates[0]
    db.set_setting("business_connection_id", fallback)
    print("Business connection unverified, using saved id", flush=True)
    return fallback


async def post_story(raw: bytes, caption):
    conn = current_connection_id() or await resolve_connection_id()
    if not conn:
        raise RuntimeError("No business connection saved yet.")
    jpeg = await asyncio.to_thread(make_story_jpeg, raw)
    content = InputStoryContentPhoto.model_construct(
        photo=BufferedInputFile(jpeg, filename="story.jpg"))
    await _bot.post_story(business_connection_id=conn, content=content,
                          active_period=config.STORY_PERIOD, caption=caption or None)


async def run_from_folder(source: str) -> bool:
    async with story_lock:
        files = list_images()
        if not files:
            await _notify(f"Story ({source}): no images left. Add more!")
            return True
        path = random.choice(files)
        try:
            with open(path, "rb") as f:
                raw = f.read()
            caption = await caption_for(raw)
            await post_story(raw, caption)
            move_to_posted(path)
        except Exception as e:
            await _notify(f"Story ({source}) failed: {e}")
            db.audit("story", "post", source, f"failed: {e}")
            return False
        left = len(files) - 1
        msg = f"Story posted ({source}): {os.path.basename(path)}\nCaption: {caption}\nImages left: {left}"
        if left <= 3:
            msg += "\nRunning low, add more images soon."
        await _notify(msg)
        db.audit("story", "post", source, f"ok {os.path.basename(path)} left={left}")
        return True
