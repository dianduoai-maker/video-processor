import os
import subprocess
from tqdm import tqdm
from concurrent.futures import ThreadPoolExecutor, as_completed
import multiprocessing
from PIL import Image
import sys

# ============================================
# 🎬 视频处理脚本 - 自动生成双封面 + 字幕 + 结尾拼接
# 功能：添加硬字幕 + Logo叠加 + 去尾巴 + 拼接结尾视频 + 生成横竖屏双封面
# ============================================

# ========== 配置参数区 ==========
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__)) or "."

# 全局变量，由用户交互选择
ENDING_CLIP = None
OVERLAY_IMAGE = None

# ✂️  去掉视频最后几秒（单位：秒）
TRIM_END = 3

# 🔤 字体名称
FONT = "PingFangSC-Regular"

# 📏 字幕字体大小
FONT_SIZE_720P = 20
FONT_SIZE_1080P = 28

# 🎞️  视频编码质量
CRF = 18

# ⚡ 编码速度
PRESET = "medium"

# ========== 竖屏封面配置 ==========
VERTICAL_RATIO = 3/4
SCALE_FACTOR = 1.30
BG_COLOR = (0, 0, 0)

# ============================================
# 📋 函数定义区
# ============================================

def get_video_info(video_path):
    """📊 获取视频信息（宽、高、帧率）"""
    cmd = [
        "ffprobe", "-v", "error",
        "-select_streams", "v:0",
        "-show_entries", "stream=width,height,r_frame_rate",
        "-of", "default=noprint_wrappers=1:nokey=1",
        video_path
    ]
    output = subprocess.check_output(cmd).decode().splitlines()
    width, height = int(output[0]), int(output[1])
    fps = round(eval(output[2]))
    return {"width": width, "height": height, "fps": fps}


def extract_first_frame(video_path, output_image):
    """🎞️ 提取视频第一帧"""
    subprocess.run([
        "ffmpeg", "-y", "-i", video_path, "-frames:v", "1", output_image
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def create_vertical_cover(horizontal_image, vertical_output):
    """📱 生成竖屏封面（130%放大 + 黑底居中）"""
    img = Image.open(horizontal_image)
    orig_width, orig_height = img.size
    
    vertical_height = int(orig_width / VERTICAL_RATIO)
    vertical_width = int(vertical_height * VERTICAL_RATIO)
    
    scaled_width = int(orig_width * SCALE_FACTOR)
    scaled_height = int(orig_height * SCALE_FACTOR)
    
    scaled_img = img.resize((scaled_width, scaled_height), Image.Resampling.LANCZOS)
    
    vertical_bg = Image.new("RGB", (vertical_width, vertical_height), BG_COLOR)
    
    paste_x = (vertical_width - scaled_width) // 2
    paste_y = (vertical_height - scaled_height) // 2
    
    if paste_x < 0 or paste_y < 0:
        crop_left = max(0, -paste_x)
        crop_top = max(0, -paste_y)
        crop_right = min(scaled_width, crop_left + vertical_width)
        crop_bottom = min(scaled_height, crop_top + vertical_height)
        scaled_img = scaled_img.crop((crop_left, crop_top, crop_right, crop_bottom))
        paste_x = max(0, paste_x)
        paste_y = max(0, paste_y)
    
    vertical_bg.paste(scaled_img, (paste_x, paste_y))
    vertical_bg.save(vertical_output, "JPEG", quality=95)


def normalize_ending(main_video, base_name):
    """🎬 转码结尾视频（匹配分辨率和帧率）"""
    video_dir = os.path.dirname(main_video)
    temp_ending = os.path.join(video_dir, f"ending_normalized_{base_name}.mp4")
    
    if os.path.exists(temp_ending):
        os.remove(temp_ending)
    
    info = get_video_info(main_video)
    
    subprocess.run([
        "ffmpeg", "-y", "-i", ENDING_CLIP,
        "-vf", f"scale={info["width"]}:{info["height"]},fps={info["fps"]}",
        "-c:v", "libx264", "-crf", str(CRF), "-preset", PRESET,
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-ar", "44100", "-b:a", "128k",
        temp_ending
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    
    return temp_ending


def process_video(video_path):
    """
    🎯 处理单个视频（主流程）
    流程：
      1. 提取第一帧作为横屏封面
      2. 生成竖屏封面（放大130% + 黑底）
      3. 添加硬字幕 + Logo叠加 + 去尾巴
      4. 拼接结尾视频
    """
    # 获取文件所在目录和文件名
    video_dir = os.path.dirname(video_path) or "."
    video_file = os.path.basename(video_path)
    
    # 生成各个文件名（所有输出都在视频同目录）
    base, ext = os.path.splitext(video_file)
    srt_file = os.path.join(video_dir, f"{base}.srt")
    output_mid = os.path.join(video_dir, f"{base}_subtitle_temp{ext}")
    output_file = os.path.join(video_dir, f"{base}_subtitle{ext}")
    snapshot_file = os.path.join(video_dir, f"{base}_h.jpg")
    vertical_cover_file = os.path.join(video_dir, f"{base}_v.jpg")

    # ========== 第一步：提取封面 ==========
    extract_first_frame(video_path, snapshot_file)
    create_vertical_cover(snapshot_file, vertical_cover_file)

    # ========== 第二步：检查字幕文件 ==========
    if not os.path.exists(srt_file):
        return f"⚠️ 无字幕文件：{srt_file}，跳过。"

    # ========== 第三步：获取视频信息 ==========
    info = get_video_info(video_path)
    font_size = FONT_SIZE_720P if info["height"] <= 720 else FONT_SIZE_1080P

    # ========== 第四步：计算去尾巴时长 ==========
    duration_cmd = [
        "ffprobe", "-v", "error", "-show_entries", "format=duration",
        "-of", "default=noprint_wrappers=1:nokey=1", video_path
    ]
    duration = float(subprocess.check_output(duration_cmd).decode().strip())
    output_duration = max(0, duration - TRIM_END)

    # ========== 第五步：处理视频（添加字幕 + Logo + 去尾巴）==========
    if OVERLAY_IMAGE:
        filter_str = (
            f"[0:v]subtitles={srt_file}:force_style='Fontname={FONT},Fontsize={font_size}'[sub];"
            f"movie={OVERLAY_IMAGE},scale=-1:80[ovrl];"
            f"[sub][ovrl]overlay=W-w-10:H-h-10[out]"
        )
        video_map = "[out]"
    else:
        filter_str = f"[0:v]subtitles={srt_file}:force_style='Fontname={FONT},Fontsize={font_size}'[out]"
        video_map = "[out]"
    
    cmd1 = [
        "ffmpeg", "-y",
        "-i", video_path,
        "-filter_complex", filter_str,
        "-map", video_map,
        "-map", "0:a",
        "-to", f"{output_duration:.3f}",
        "-c:v", "libx264", "-crf", str(CRF), "-preset", PRESET,
        "-tune", "film", "-pix_fmt", "yuv420p",
        "-r", str(info["fps"]), "-c:a", "copy",
        output_mid
    ]
    result1 = subprocess.run(cmd1, capture_output=True, text=True)
    if result1.returncode != 0:
        return f"❌ 字幕处理失败：{result1.stderr}"

    # ========== 第六步：拼接结尾视频 ==========
    if ENDING_CLIP and os.path.exists(ENDING_CLIP):
        normalized_ending = normalize_ending(video_path, base)
        cmd2 = [
            "ffmpeg", "-y",
            "-i", output_mid, "-i", normalized_ending,
            "-filter_complex", "[0:v][0:a][1:v][1:a]concat=n=2:v=1:a=1[v][a]",
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-crf", str(CRF), "-preset", PRESET,
            "-pix_fmt", "yuv420p",
            output_file
        ]
        result2 = subprocess.run(cmd2, capture_output=True, text=True)
        if result2.returncode != 0:
            return f"❌ 拼接结尾失败：{result2.stderr}"

        if os.path.exists(normalized_ending):
            os.remove(normalized_ending)
        if os.path.exists(output_mid):
            os.remove(output_mid)
    else:
        os.rename(output_mid, output_file)

    return f"✅ 输出完成：{output_file}
   📱 横屏封面：{snapshot_file}
   📱 竖屏封面：{vertical_cover_file}"


def find_all_videos(root_path="."):
    """🔍 递归扫描所有视频文件"""
    videos = []
    
    for file in os.listdir(root_path):
        file_path = os.path.join(root_path, file)
        
        if os.path.isfile(file_path) and file.lower().endswith(".mp4") and "ending" not in file.lower():
            videos.append(file_path)
        elif os.path.isdir(file_path):
            videos.extend(find_all_videos(file_path))
    
    return videos


def select_ending_video():
    """🎬 让用户选择片尾视频"""
    ending_files = [f for f in os.listdir(SCRIPT_DIR) 
                   if f.lower().endswith(".mp4") and "ending" in f.lower()]
    
    if not ending_files:
        print("⚠️  未找到片尾视频（文件名需包含'ending'）")
        return None
    
    print("
🎬 找到以下片尾视频：")
    for i, file in enumerate(ending_files, 1):
        print(f"   {i}. {file}")
    print(f"   0. 不使用片尾（跳过拼接）")
    
    while True:
        try:
            sys.stdout.write("
请选择片尾视频编号 (0-{0}): ".format(len(ending_files)))
            sys.stdout.flush()
            choice = sys.stdin.readline().strip()
            if not choice:
                continue
            choice_num = int(choice)
            if 0 <= choice_num <= len(ending_files):
                if choice_num == 0:
                    print("✅ 已选择：不使用片尾
")
                    return None
                else:
                    selected = ending_files[choice_num - 1]
                    print(f"✅ 已选择：{selected}
")
                    return os.path.join(SCRIPT_DIR, selected)
            else:
                print(f"❌ 请输入 0-{len(ending_files)} 之间的数字")
        except ValueError:
            print("❌ 请输入有效的数字")


def select_overlay_image():
    """🖼️ 让用户选择Logo图片"""
    image_extensions = (".png", ".jpg", ".jpeg", ".bmp", ".gif")
    overlay_files = [f for f in os.listdir(SCRIPT_DIR) 
                    if f.lower().endswith(image_extensions) and "overlay" in f.lower()]
    
    if not overlay_files:
        print("⚠️  未找到Logo图片（文件名需包含'overlay'）")
        return None
    
    print("
🖼️  找到以下Logo图片：")
    for i, file in enumerate(overlay_files, 1):
        print(f"   {i}. {file}")
    print(f"   0. 不使用Logo（跳过叠加）")
    
    while True:
        try:
            sys.stdout.write("
请选择Logo图片编号 (0-{0}): ".format(len(overlay_files)))
            sys.stdout.flush()
            choice = sys.stdin.readline().strip()
            if not choice:
                continue
            choice_num = int(choice)
            if 0 <= choice_num <= len(overlay_files):
                if choice_num == 0:
                    print("✅ 已选择：不使用Logo
")
                    return None
                else:
                    selected = overlay_files[choice_num - 1]
                    print(f"✅ 已选择：{selected}
")
                    return os.path.join(SCRIPT_DIR, selected)
            else:
                print(f"❌ 请输入 0-{len(overlay_files)} 之间的数字")
        except ValueError:
            print("❌ 请输入有效的数字")


# ============================================
# 🚀 主程序入口
# ============================================

if __name__ == "__main__":
    print("="*60)
    print("🎬 视频处理脚本 - 配置选择")
    print("="*60)
    
    ENDING_CLIP = select_ending_video()
    OVERLAY_IMAGE = select_overlay_image()
    
    print("="*60)
    print()
    
    videos = find_all_videos(".")
    
    if not videos:
        print("❌ 未找到可处理的视频文件。")
    else:
        videos.sort()
        
        print(f"📹 找到 {len(videos)} 个视频文件：")
        for v in videos:
            print(f"   • {v}")
        print()
        
        cpu_count = max(1, multiprocessing.cpu_count() - 1)
        print(f"🧠 检测到 {cpu_count} 核 CPU，自动并行处理...
")
        
        results = []
        with ThreadPoolExecutor(max_workers=cpu_count) as executor:
            futures = {executor.submit(process_video, v): v for v in videos}
            for future in tqdm(as_completed(futures), total=len(futures), desc="Processing videos"):
                results.append(future.result())
        
        print("
" + "="*60)
        print("
".join(results))
        print("
✅ 所有视频处理完成！")
