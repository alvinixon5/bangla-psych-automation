import io
import os
import json
import asyncio
import random
import subprocess
import textwrap
from urllib.parse import quote
import requests
import edge_tts
from PIL import Image, ImageDraw, ImageFont, ImageEnhance
from moviepy import VideoFileClip, AudioFileClip, ImageClip, CompositeVideoClip, concatenate_videoclips

from research_engine import generate_researched_package, ResearchedContentPackage
from uploader import publish_all

HISTORY_FILE = "history.json"
TEMP_DIR = "temp"
FONT_PATH = "fonts/BanglaBold.ttf"

VOICE = "bn-BD-NabanitaNeural"
BASE_PITCH = "-4Hz"

VARIANTS = {
    "vertical_9x16": (1080, 1920, "video_yt.mp4"),   # YouTube Shorts
    "portrait_4x5": (1080, 1350, "video_fb.mp4"),    # Facebook Page / Reels
}


def load_history() -> dict:
    if os.path.exists(HISTORY_FILE):
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    return {"topics": []}


def save_history(history: dict):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history, f, ensure_ascii=False, indent=2)


def get_scene_rate(scene_index: int, total_scenes: int) -> str:
    """দৃশ্যের অবস্থান অনুযায়ী আবেগ ও গতির সূক্ষ্ম তারতম্য নির্ধারণ করে"""
    if scene_index == 0:
        return "-4%"   # দৃশ্য ১: হুক
    elif scene_index in (5, 6) or (total_scenes >= 6 and scene_index == total_scenes - 2):
        return "-12%"  # দৃশ্য ৬-৭: আবেগের দৃশ্য
    elif scene_index == total_scenes - 1:
        return "-6%"   # দৃশ্য ৮: শেষের প্রশ্ন
    else:
        return "-8%"   # দৃশ্য ২-৫: মাঝের ব্যাখ্যা


async def generate_scene_voiceover(text: str, output_mp3: str, scene_index: int, total_scenes: int):
    rate = get_scene_rate(scene_index, total_scenes)
    communicate = edge_tts.Communicate(text, VOICE, rate=rate, pitch=BASE_PITCH)
    await communicate.save(output_mp3)


def sanitize_and_verify_video(raw_path: str, clean_path: str) -> bool:
    """Pixabay 3D ভিডিওর মেটাডাটা পরিষ্কার করে MoviePy-উপযোগী স্ট্যান্ডার্ড MP4 বানায়"""
    try:
        cmd = [
            "ffmpeg", "-y",
            "-i", raw_path,
            "-map", "0:v:0",
            "-an",
            "-c:v", "libx264",
            "-preset", "ultrafast",
            "-crf", "22",
            "-pix_fmt", "yuv420p",
            "-r", "24",
            "-movflags", "+faststart",
            clean_path,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        test_clip = VideoFileClip(clean_path)
        dur = test_clip.duration
        test_clip.close()
        return bool(dur and dur > 1.0)
    except Exception:
        return False


def download_3d_animation_video(query: str, output_path: str, used_ids: set) -> bool:
    """Pixabay থেকে শুধুমাত্র আসল 3D রেন্ডার ও 3D অ্যানিমেশন ভিডিও সংগ্রহ করে"""
    api_key = os.getenv("PIXABAY_API_KEY")
    if not api_key:
        return False

    temp_dl = output_path + ".dl.mp4"
    clean_q = query.lower().replace("3d", "").strip()

    search_queries = [
        f"3d {clean_q}",
        f"3d animation {clean_q}",
        "3d render abstract dark",
        "3d brain neural network",
        "3d geometric dark background",
        "3d silhouette dark room",
    ]

    for q in search_queries:
        url = "https://pixabay.com/api/videos/"
        params = {
            "key": api_key,
            "q": q,
            "per_page": 12,
            "safesearch": "true",
        }
        try:
            res = requests.get(url, params=params, timeout=20).json()
            hits = res.get("hits", [])
            random.shuffle(hits)
            for hit in hits:
                vid_id = hit.get("id")
                if vid_id in used_ids:
                    continue
                videos = hit.get("videos", {})
                video_info = videos.get("medium") or videos.get("large") or videos.get("small")
                if video_info and video_info.get("url"):
                    vid_url = video_info["url"]
                    r = requests.get(vid_url, stream=True, timeout=30)
                    if r.status_code == 200:
                        with open(temp_dl, "wb") as f:
                            for chunk in r.iter_content(chunk_size=8192):
                                f.write(chunk)

                        is_valid = sanitize_and_verify_video(temp_dl, output_path)
                        if os.path.exists(temp_dl):
                            os.remove(temp_dl)

                        if is_valid:
                            used_ids.add(vid_id)
                            return True
        except Exception as e:
            print(f"   [Pixabay 3D Warning] '{q}' সার্চে সমস্যা: {e}")
    return False


def download_lofi_bgm(output_path: str) -> bool:
    """মৃদু অ্যাম্বিয়েন্ট ব্যাকগ্রাউন্ড টোন তৈরি করে"""
    try:
        cmd = [
            "ffmpeg", "-y",
            "-f", "lavfi",
            "-i", "anoisesrc=d=60:c=pink:r=44100:a=0.015",
            "-af", "lowpass=f=400,highpass=f=80",
            output_path,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return os.path.exists(output_path)
    except Exception:
        return False


def get_bengali_font(size: int):
    if os.path.exists(FONT_PATH):
        return ImageFont.truetype(FONT_PATH, size)
    fallback_fonts = [
        "/usr/share/fonts/truetype/lohit-bengali/Lohit-Bengali.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for fp in fallback_fonts:
        if os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def get_english_badge_font(size: int):
    badge_fonts = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    ]
    for fp in badge_fonts:
        if os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def create_cinematic_subtitle_overlay(text: str, width: int, height: int, output_png: str):
    """3D ভিডিওর ওপর ডার্ক গ্রেডিয়েন্ট ভিনিয়েট এবং আধুনিক গ্লাস-কার্ড বাংলা সাবটাইটেল তৈরি করে"""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    grad_start = int(height * 0.55)
    for y in range(grad_start, height):
        alpha = int(((y - grad_start) / (height - grad_start)) * 175)
        draw.line([(0, y), (width, y)], fill=(8, 10, 16, alpha))

    font_size = int(width * 0.052)
    font = get_bengali_font(font_size)

    wrapped_lines = textwrap.wrap(text, width=22)
    if not wrapped_lines:
        wrapped_lines = [text]

    line_heights = []
    max_line_w = 0
    for line in wrapped_lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        max_line_w = max(max_line_w, w)
        line_heights.append(h)

    line_spacing = int(font_size * 0.36)
    total_text_h = sum(line_heights) + line_spacing * (len(wrapped_lines) - 1)

    pad_x = int(width * 0.06)
    pad_y = int(height * 0.022)
    box_w = min(width - 80, max_line_w + pad_x * 2)
    box_h = total_text_h + pad_y * 2

    box_x1 = (width - box_w) // 2
    box_y1 = int(height * 0.74) - (box_h // 2)
    box_x2 = box_x1 + box_w
    box_y2 = box_y1 + box_h

    draw.rounded_rectangle(
        [box_x1, box_y1, box_x2, box_y2],
        radius=22,
        fill=(10, 12, 18, 185),
        outline=(255, 215, 100, 70),
        width=2,
    )

    current_y = box_y1 + pad_y
    for idx, line in enumerate(wrapped_lines):
        bbox = draw.textbbox((0, 0), line, font=font)
        w = bbox[2] - bbox[0]
        x = (width - w) // 2
        draw.text((x + 2, current_y + 2), line, font=font, fill=(0, 0, 0, 210))
        draw.text((x, current_y), line, font=font, fill=(255, 255, 255, 255))
        current_y += line_heights[idx] + line_spacing

    img.save(output_png, "PNG")


def _crop_and_resize_pil(img: Image.Image, target_w: int, target_h: int) -> Image.Image:
    src_ratio = img.width / img.height
    target_ratio = target_w / target_h
    if src_ratio > target_ratio:
        new_w = int(img.height * target_ratio)
        left = (img.width - new_w) // 2
        img = img.crop((left, 0, left + new_w, img.height))
    else:
        new_h = int(img.width / target_ratio)
        top = (img.height - new_h) // 2
        img = img.crop((0, top, img.width, top + new_h))
    return img.resize((target_w, target_h), Image.Resampling.LANCZOS)


def generate_ai_3d_thumbnail_art(topic_slug: str, visual_hint: str, bg_video_path: str) -> Image.Image:
    """Pollinations.ai থেকে ফ্রি হাই-কনট্রাস্ট 3D সাইকোলজি আর্ট তৈরি করে (ব্যর্থ হলে ভিডিও ফ্রেম ব্যাকআপ নেয়)"""
    clean_topic = topic_slug.replace("-", " ").strip()
    clean_hint = visual_hint.replace("3d", "").strip()
    prompt = (
        f"3D Blender Unreal Engine 5 cinematic render, dramatic dark human psychology art about {clean_topic}, "
        f"{clean_hint}, glowing neural energy and mysterious hooded silhouette, strong cyan and warm gold rim lighting, "
        f"centered focal subject in upper middle, dark moody background, hyper detailed 8k, no text, no letters, no watermark"
    )
    seed = random.randint(1000, 999999)
    url = f"https://image.pollinations.ai/prompt/{quote(prompt)}?width=1080&height=1920&nologo=true&seed={seed}"

    try:
        res = requests.get(url, timeout=35)
        if res.status_code == 200 and len(res.content) > 15000:
            art_img = Image.open(io.BytesIO(res.content)).convert("RGB")
            art_img = ImageEnhance.Contrast(art_img).enhance(1.15)
            art_img = ImageEnhance.Color(art_img).enhance(1.12)
            print("   [Thumbnail] ফ্রি AI 3D আর্টওয়ার্ক সফলভাবে তৈরি হয়েছে।")
            return art_img
    except Exception as e:
        print(f"   [Thumbnail Warning] AI আর্ট তৈরিতে দেরি হওয়ায় ভিডিও ফ্রেম ব্যাকআপ নেওয়া হচ্ছে: {e}")

    # ব্যাকআপ: প্রথম 3D ভিডিও ক্লিপের ফ্রেম থেকে হাই-কনট্রাস্ট বেস তৈরি
    if bg_video_path and os.path.exists(bg_video_path):
        try:
            clip = VideoFileClip(bg_video_path)
            frame = clip.get_frame(min(1.0, clip.duration / 2))
            clip.close()
            fallback_img = Image.fromarray(frame).convert("RGB")
            fallback_img = _crop_and_resize_pil(fallback_img, 1080, 1920)
            fallback_img = ImageEnhance.Contrast(fallback_img).enhance(1.22)
            return fallback_img
        except Exception:
            pass

    return Image.new("RGB", (1080, 1920), (14, 18, 28))


def create_studio_thumbnail(base_art: Image.Image, hook_text: str, output_jpg: str, width: int = 1080, height: int = 1920):
    """MrBeast-স্টাইল ফোকাল কম্পোজিশন, ভিনিয়েট এবং টু-টোন বাংলা টাইপোগ্রাফি দিয়ে প্রো থাম্বনেইল বানায়"""
    canvas = _crop_and_resize_pil(base_art, width, height).convert("RGBA")
    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)

    # ওপরের ব্যাজের জন্য হালকা টপ গ্রেডিয়েন্ট
    top_grad_end = int(height * 0.22)
    for y in range(0, top_grad_end):
        alpha = int(((top_grad_end - y) / top_grad_end) * 185)
        draw.line([(0, y), (width, y)], fill=(6, 8, 14, alpha))

    # নিচের বাংলা হুকের জন্য গভীর সিনেমাটিক বটম গ্রেডিয়েন্ট (মাঝের 3D সাবজেক্ট একদম পরিষ্কার থাকবে)
    bot_grad_start = int(height * 0.48)
    for y in range(bot_grad_start, height):
        progress = (y - bot_grad_start) / (height - bot_grad_start)
        alpha = min(235, int((progress ** 1.25) * 240))
        draw.line([(0, y), (width, y)], fill=(6, 8, 14, alpha))

    canvas = Image.alpha_composite(canvas, overlay)
    draw = ImageDraw.Draw(canvas)

    # সূক্ষ্ম সোনালি-নীল প্রিমিয়াম ফ্রেম বর্ডার
    margin = 24
    draw.rounded_rectangle(
        [margin, margin, width - margin, height - margin],
        radius=32,
        outline=(255, 214, 10, 110),
        width=3,
    )

    # টপ ক্যাটাগরি ব্যাজ: MIND DECODE • PSYCHOLOGY
    badge_text = "MIND DECODE  •  PSYCHOLOGY"
    badge_font = get_english_badge_font(int(width * 0.026))
    b_bbox = draw.textbbox((0, 0), badge_text, font=badge_font)
    bw = b_bbox[2] - b_bbox[0]
    bh = b_bbox[3] - b_bbox[1]
    b_pad_x, b_pad_y = 32, 14
    bx1 = (width - (bw + b_pad_x * 2)) // 2
    by1 = int(height * 0.065)
    bx2 = bx1 + bw + b_pad_x * 2
    by2 = by1 + bh + b_pad_y * 2

    draw.rounded_rectangle(
        [bx1, by1, bx2, by2],
        radius=30,
        fill=(12, 16, 26, 215),
        outline=(0, 220, 255, 160),
        width=2,
    )
    draw.text((bx1 + b_pad_x, by1 + b_pad_y - 2), badge_text, font=badge_font, fill=(130, 240, 255, 255))

    # টু-টোন বড় বাংলা হুক টাইপোগ্রাফি (সাদা + উজ্জ্বল হলুদ হাইলাইট)
    clean_hook = hook_text.strip() if hook_text else "মনের গোপন রহস্য"
    font = get_bengali_font(int(width * 0.095))
    lines = textwrap.wrap(clean_hook, width=13)
    if not lines:
        lines = [clean_hook]

    line_metrics = []
    for line in lines:
        bbox = draw.textbbox((0, 0), line, font=font)
        line_metrics.append((line, bbox[2] - bbox[0], bbox[3] - bbox[1]))

    line_gap = int(width * 0.032)
    total_h = sum(h for _, _, h in line_metrics) + line_gap * (len(line_metrics) - 1)
    y_cursor = int(height * 0.72) - (total_h // 2)

    for idx, (line, lw, lh) in enumerate(line_metrics):
        x = (width - lw) // 2
        # প্রথম লাইন সাদা এবং মূল পাঞ্চলাইন উজ্জ্বল সোনালি রঙের হবে
        if len(line_metrics) == 1 or idx >= len(line_metrics) - 1:
            text_color = (255, 214, 10, 255)   # উজ্জ্বল গোল্ড-ইয়েলো
        else:
            text_color = (255, 255, 255, 255)  # ধবধবে সাদা

        # গাঢ় ড্রপ শ্যাডো ও আউটলাইন যাতে যেকোনো ব্যাকগ্রাউন্ডে লেখা ঝকঝকে দেখায়
        for dx in (-4, 0, 4):
            for dy in (-4, 0, 4):
                if dx != 0 or dy != 0:
                    draw.text((x + dx, y_cursor + dy), line, font=font, fill=(0, 0, 0, 235))
        draw.text((x + 6, y_cursor + 8), line, font=font, fill=(0, 0, 0, 245))
        draw.text((x, y_cursor), line, font=font, fill=text_color)
        y_cursor += lh + line_gap

    canvas.convert("RGB").save(output_jpg, "JPEG", quality=94)


def fit_clip_to_canvas(clip: VideoFileClip, target_w: int, target_h: int, duration: float) -> VideoFileClip:
    if clip.duration < duration:
        loops = int(duration // clip.duration) + 2
        clip = concatenate_videoclips([clip] * loops)
    clip = clip.subclipped(0, duration)

    clip_ratio = clip.w / clip.h
    target_ratio = target_w / target_h

    if clip_ratio > target_ratio:
        new_w = int(clip.h * target_ratio)
        x1 = (clip.w - new_w) // 2
        clip = clip.cropped(x1=x1, y1=0, x2=x1 + new_w, y2=clip.h)
    else:
        new_h = int(clip.w / target_ratio)
        y1 = (clip.h - new_h) // 2
        clip = clip.cropped(x1=0, y1=y1, x2=clip.w, y2=y1 + new_h)

    return clip.resized((target_w, target_h))


def mix_bgm_and_normalize(input_video: str, bgm_path: str, output_video: str):
    """FFmpeg loudnorm (-14 LUFS) দিয়ে ভয়েস নরমালাইজ করে এবং মৃদু BGM মিক্স করে"""
    if bgm_path and os.path.exists(bgm_path):
        cmd = [
            "ffmpeg", "-y",
            "-i", input_video,
            "-stream_loop", "-1", "-i", bgm_path,
            "-filter_complex",
            "[0:a]loudnorm=I=-14:TP=-1.5:LRA=11[voice];"
            "[1:a]volume=0.10,highpass=f=120,lowpass=f=6000[bgm];"
            "[voice][bgm]amix=inputs=2:duration=first:dropout_transition=2[aout]",
            "-map", "0:v",
            "-map", "[aout]",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k",
            output_video,
        ]
    else:
        cmd = [
            "ffmpeg", "-y",
            "-i", input_video,
            "-af", "loudnorm=I=-14:TP=-1.5:LRA=11",
            "-c:v", "copy",
            "-c:a", "aac",
            "-b:a", "192k",
            output_video,
        ]
    subprocess.run(cmd, check=True)


def main():
    os.makedirs(TEMP_DIR, exist_ok=True)
    history = load_history()
    past_topics = history.get("topics", [])

    print("১. সাইকোলজি স্ক্রিপ্ট সংগ্রহ করা হচ্ছে...")
    pkg: ResearchedContentPackage = generate_researched_package(past_topics)
    print(f"   নির্বাচিত টপিক: {pkg.topic_slug} ({pkg.yt_title})")

    print("২. প্রতিটি দৃশ্যের জন্য ডাইনামিক ভয়েসওভার ও 3D অ্যানিমেশন সংগ্রহ হচ্ছে...")
    used_video_ids = set()
    scene_assets = []
    total_scenes = len(pkg.scenes)

    for idx, scene in enumerate(pkg.scenes):
        scene_mp3 = os.path.join(TEMP_DIR, f"scene_{idx}.mp3")
        scene_mp4 = os.path.join(TEMP_DIR, f"raw_{idx}.mp4")

        asyncio.run(generate_scene_voiceover(scene.narration, scene_mp3, idx, total_scenes))
        audio_clip = AudioFileClip(scene_mp3)
        padded_duration = audio_clip.duration + 0.4

        downloaded = download_3d_animation_video(scene.pixabay_query, scene_mp4, used_video_ids)
        if not downloaded:
            raise RuntimeError(f"দৃশ্য {idx + 1}-এর জন্য কোনো 3D অ্যানিমেশন ভিডিও পাওয়া যায়নি।")

        scene_assets.append({
            "index": idx,
            "mp3": scene_mp3,
            "mp4": scene_mp4,
            "duration": padded_duration,
            "screen_text": scene.screen_text,
            "query": scene.pixabay_query,
        })
        audio_clip.close()

    print("৩. স্টুডিও-মানের AI 3D থাম্বনেইল এবং BGM প্রস্তুত হচ্ছে...")
    base_art = generate_ai_3d_thumbnail_art(
        pkg.topic_slug,
        scene_assets[0]["query"],
        scene_assets[0]["mp4"],
    )
    thumb_yt_path = os.path.join(TEMP_DIR, "thumb_yt.jpg")
    create_studio_thumbnail(base_art, pkg.thumbnail_hook, thumb_yt_path, 1080, 1920)

    bgm_path = os.path.join(TEMP_DIR, "soft_bgm.mp3")
    has_bgm = download_lofi_bgm(bgm_path)

    rendered_files = {"thumb_yt": thumb_yt_path}

    print("৪. 3D ভিডিও রেন্ডারিং ও -14 LUFS অডিও মিক্সিং শুরু হচ্ছে...")
    for variant_key, (w, h, filename) in VARIANTS.items():
        print(f"   -> {variant_key} ({w}x{h}) তৈরি হচ্ছে...")
        clips_to_concat = []
        opened_resources = []

        # ভিডিওর শুরুতে ০.৪ সেকেন্ডের স্টুডিও থাম্বনেইল কভার কার্ড যুক্ত করা হচ্ছে
        variant_thumb = os.path.join(TEMP_DIR, f"thumb_{variant_key}.jpg")
        create_studio_thumbnail(base_art, pkg.thumbnail_hook, variant_thumb, w, h)
        intro_thumb_clip = ImageClip(variant_thumb).with_duration(0.4)
        clips_to_concat.append(intro_thumb_clip)

        for asset in scene_assets:
            idx = asset["index"]
            dur = asset["duration"]

            v_clip = VideoFileClip(asset["mp4"]).without_audio()
            opened_resources.append(v_clip)
            fitted_v = fit_clip_to_canvas(v_clip, w, h, dur)

            sub_png = os.path.join(TEMP_DIR, f"sub_{variant_key}_{idx}.png")
            create_cinematic_subtitle_overlay(asset["screen_text"], w, h, sub_png)
            sub_clip = ImageClip(sub_png).with_duration(dur)

            a_clip = AudioFileClip(asset["mp3"])
            opened_resources.append(a_clip)

            comp = CompositeVideoClip([fitted_v, sub_clip]).with_duration(dur).with_audio(a_clip)
            clips_to_concat.append(comp)

        final_raw = concatenate_videoclips(clips_to_concat, method="compose")
        pre_bgm_path = os.path.join(TEMP_DIR, f"pre_bgm_{filename}")
        final_out_path = os.path.join(TEMP_DIR, filename)

        final_raw.write_videofile(
            pre_bgm_path,
            fps=24,
            codec="libx264",
            audio_codec="aac",
            preset="veryfast",
            threads=4,
            logger=None,
        )

        final_raw.close()
        for res in opened_resources:
            try:
                res.close()
            except Exception:
                pass

        mix_bgm_and_normalize(pre_bgm_path, bgm_path if has_bgm else "", final_out_path)
        rendered_files[variant_key] = final_out_path

    print("৫. YouTube ও Facebook-এ SEO টাইটেল ও ক্যাপশনসহ আপলোড হচ্ছে...")
    publish_all(rendered_files, pkg)

    past_topics.append(pkg.topic_slug)
    history["topics"] = past_topics
    save_history(history)
    print("সব কাজ সফলভাবে সম্পন্ন ও হিস্ট্রি আপডেট হয়েছে!")


if __name__ == "__main__":
    main()
