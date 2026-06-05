from fastapi import FastAPI, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
import yt_dlp
import asyncio
import edge_tts
import os
import json
import subprocess
from pathlib import Path
from typing import List, Dict
from deep_translator import GoogleTranslator


# ========== FFMPEG YO'LINI ANIQLASH ==========
def find_ffmpeg():
    if os.path.exists("ffmpeg.exe"):
        return "ffmpeg.exe"
    for path in os.environ.get('PATH', '').split(';'):
        if not path:
            continue
        exe = os.path.join(path.strip(), 'ffmpeg.exe')
        if os.path.exists(exe):
            return exe
    common_paths = [
        "C:/ffmpeg/bin/ffmpeg.exe",
        "C:/Program Files/ffmpeg/bin/ffmpeg.exe",
    ]
    for p in common_paths:
        if os.path.exists(p):
            return p
    return "ffmpeg"


FFMPEG_PATH = find_ffmpeg()
print(f"🎬 FFmpeg: {FFMPEG_PATH}")

# ========== TRANSLATOR ==========
translator = GoogleTranslator(source='auto', target='uz')
print(f"🌐 Google Translate (deep-translator) tayyor")

# ============================================

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

BASE_DIR = Path("C:/Users/Salom/PycharmProjects/tarjima")
CACHE_DIR = BASE_DIR / "cache"
CACHE_DIR.mkdir(exist_ok=True)

processing_status = {}


# ============================================================
# SUBTITLE
# ============================================================

@app.get("/subtitles/{video_id}")
async def get_subtitles(video_id: str):
    cache_file = CACHE_DIR / f"{video_id}_subs.json"

    if cache_file.exists():
        with open(cache_file, 'r', encoding='utf-8') as f:
            return json.load(f)

    url = f"https://youtube.com/watch?v={video_id}"

    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'skip_download': True,
        'writeautomaticsub': True,
        'subtitleslangs': ['en', 'en-US', 'ru', 'ru-RU'],
        'subtitlesformat': 'json3',
    }

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)

            auto_subs = info.get('automatic_captions', {})
            manual_subs = info.get('subtitles', {})

            sub_data = None
            selected_lang = None

            for lang in ['en', 'en-US', 'ru', 'ru-RU']:
                if lang in auto_subs:
                    sub_data = auto_subs[lang]
                    selected_lang = lang
                    break
                if lang in manual_subs:
                    sub_data = manual_subs[lang]
                    selected_lang = lang
                    break

            if not sub_data:
                return {
                    "error": "Subtitle topilmadi",
                    "available": list(auto_subs.keys())
                }

            json3_url = None
            for fmt in sub_data:
                if fmt.get('ext') == 'json3':
                    json3_url = fmt['url']
                    break

            if not json3_url:
                json3_url = sub_data[0]['url']

            import urllib.request
            with urllib.request.urlopen(json3_url) as response:
                sub_json = json.loads(response.read().decode('utf-8'))

            subtitles = parse_json3(sub_json)

            result = {
                "subtitles": subtitles,
                "count": len(subtitles),
                "language": selected_lang
            }

            with open(cache_file, 'w', encoding='utf-8') as f:
                json.dump(result, f, ensure_ascii=False)

            return result

    except Exception as e:
        return {"error": str(e)}


def parse_json3(sub_json: dict) -> List[Dict]:
    subtitles = []
    events = sub_json.get('events', [])

    for event in events:
        if 'segs' not in event:
            continue

        start_ms = event.get('tStartMs', 0)
        duration_ms = event.get('dDurationMs', 0)

        text_parts = []
        for seg in event['segs']:
            if 'utf8' in seg:
                text_parts.append(seg['utf8'])

        text = ''.join(text_parts).strip()
        if not text or text == '\n':
            continue

        subtitles.append({
            'start': round(start_ms / 1000, 3),
            'end': round((start_ms + duration_ms) / 1000, 3),
            'text': text,
            'duration': round(duration_ms / 1000, 3)
        })

    return subtitles


# ============================================================
# TARJIMA
# ============================================================

async def translate_text(text: str) -> str:
    """Matnni o'zbek tiliga tarjima qilish"""
    if not text or not text.strip():
        return text

    try:
        result = translator.translate(text)
        print(f"   🔄 Tarjima: '{text[:50]}...' -> '{result[:50]}...'")
        return result
    except Exception as e:
        print(f"   ⚠️ Tarjima xato: {e}")
        return text


# ============================================================
# PROCESS
# ============================================================

@app.post("/process/{video_id}")
async def process_video(video_id: str, background_tasks: BackgroundTasks):
    print(f"\n🚀 Process: {video_id}")

    processing_status[video_id] = {
        "status": "queued",
        "progress": 0,
        "total_chunks": 0,
        "completed_chunks": 0,
        "message": "Navbatda..."
    }

    background_tasks.add_task(process_task, video_id)
    return {"status": "queued", "video_id": video_id}


@app.get("/status/{video_id}")
async def get_status(video_id: str):
    return processing_status.get(video_id, {"status": "not_found"})


async def process_task(video_id: str):
    try:
        subs_file = CACHE_DIR / f"{video_id}_subs.json"
        if not subs_file.exists():
            processing_status[video_id] = {"status": "error", "message": "Subtitle yo'q"}
            return

        with open(subs_file, 'r', encoding='utf-8') as f:
            data = json.load(f)

        subtitles = data.get('subtitles', [])

        if not subtitles:
            processing_status[video_id] = {"status": "error", "message": "Bo'sh"}
            return

        chunk_size = 3
        chunks = [subtitles[i:i + chunk_size] for i in range(0, len(subtitles), chunk_size)]

        processing_status[video_id].update({
            "status": "processing",
            "total_chunks": len(chunks),
            "total_subs": len(subtitles),
            "message": f"{len(chunks)} chunk..."
        })

        chunk_files = []
        for i, chunk in enumerate(chunks):
            chunk_file = await process_chunk(video_id, i, chunk)
            chunk_files.append(chunk_file)

            processing_status[video_id].update({
                "completed_chunks": i + 1,
                "progress": int((i + 1) / len(chunks) * 100),
                "message": f"Chunk {i + 1}/{len(chunks)}"
            })

        final_wav = CACHE_DIR / f"{video_id}_final.wav"
        await merge_audio(video_id, chunk_files, str(final_wav))

        final_mp3 = CACHE_DIR / f"{video_id}_final.mp3"
        await convert_mp3(str(final_wav), str(final_mp3))

        cleanup_chunks(video_id, chunk_files)

        processing_status[video_id] = {
            "status": "completed",
            "progress": 100,
            "message": "Tayyor!",
            "audio_url": f"/audio/{video_id}"
        }
        print(f"✅ Tayyor: {video_id}")

    except Exception as e:
        print(f"❌ Xato: {e}")
        processing_status[video_id] = {"status": "error", "message": str(e)}


async def process_chunk(video_id: str, idx: int, subtitles: List[Dict]) -> str:
    texts = []
    for sub in subtitles:
        translated = await translate_text(sub['text'])
        texts.append(translated)

    full_text = ". ".join(texts)
    print(f"   📝 Chunk {idx}: {len(full_text)} belgi")

    voice = "uz-UZ-SardorNeural"
    chunk_mp3 = CACHE_DIR / f"{video_id}_chunk_{idx}.mp3"

    communicate = edge_tts.Communicate(full_text, voice)
    await communicate.save(str(chunk_mp3))

    return str(chunk_mp3)


async def merge_audio(video_id: str, chunk_files: List[str], output: str):
    list_file = CACHE_DIR / f"{video_id}_list.txt"

    with open(list_file, 'w', encoding='utf-8') as f:
        for cf in chunk_files:
            f.write(f"file '{os.path.abspath(cf)}'\n")

    cmd = [FFMPEG_PATH, '-y', '-f', 'concat', '-safe', '0', '-i', str(list_file), '-ar', '44100', '-ac', '2', output]
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        raise Exception(f"FFmpeg: {result.stderr}")


async def convert_mp3(input_file: str, output_file: str):
    cmd = [FFMPEG_PATH, '-y', '-i', input_file, '-codec:a', 'libmp3lame', '-qscale:a', '2', '-ar', '44100', '-ac', '2',
           output_file]
    result = subprocess.run(cmd, capture_output=True, text=True)

    if result.returncode != 0:
        raise Exception(f"FFmpeg MP3: {result.stderr}")


def cleanup_chunks(video_id: str, chunk_files: List[str]):
    for cf in chunk_files:
        try:
            os.remove(cf)
        except:
            pass

    list_file = CACHE_DIR / f"{video_id}_list.txt"
    if list_file.exists():
        try:
            os.remove(list_file)
        except:
            pass


@app.get("/audio/{video_id}")
async def get_audio(video_id: str):
    mp3 = CACHE_DIR / f"{video_id}_final.mp3"
    wav = CACHE_DIR / f"{video_id}_final.wav"

    if mp3.exists():
        return FileResponse(str(mp3), media_type="audio/mpeg")
    if wav.exists():
        return FileResponse(str(wav), media_type="audio/wav")

    return {"error": "Topilmadi"}


if __name__ == "__main__":
    import uvicorn

    print("🎙️ Server: http://localhost:8000")
    uvicorn.run(app, host="0.0.0.0", port=8000)