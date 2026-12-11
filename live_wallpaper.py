import sys
import os
import ctypes
from ctypes import wintypes
import threading
import queue
import cv2
import numpy as np
import win32gui
import win32con
import win32api
import win32com.client
import time
import traceback

# Config
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
LOG_PATH = os.path.join(SCRIPT_DIR, "wallpaper_log.txt")
PID_PATH = os.path.join(SCRIPT_DIR, "wallpaper.pid")
OPTIMIZED_VIDEO_NAME = "wallpaer_optimized.mp4"
VIDEO_NAME = "wallpaer.mp4"
FALLBACK_VIDEO_NAME = "HarryPotterScreenSaver.mp4"
WND_CLASS_NAME = "AntigravityLiveWallpaperWnd"


def log_message(message):
    try:
        with open(LOG_PATH, "a") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} - {message}\n")
    except Exception:
        pass


# Set DPI Awareness to prevent scaling/blurring issues on high-DPI screens
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


_SetDIBitsToDevice = ctypes.windll.gdi32.SetDIBitsToDevice
_SetDIBitsToDevice.argtypes = [
    wintypes.HDC,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
    wintypes.UINT,
    ctypes.c_void_p,
    ctypes.c_void_p,
    wintypes.UINT,
]
_SetDIBitsToDevice.restype = ctypes.c_int


def get_video_spec():
    # Prefer pre-scaled & pre-rotated 1080p video for zero per-frame resize/rotate overhead
    candidates = [
        (OPTIMIZED_VIDEO_NAME, False),
        (VIDEO_NAME, True),
        (FALLBACK_VIDEO_NAME, False),
    ]
    for name, rotate_180 in candidates:
        video_path = os.path.join(SCRIPT_DIR, name)
        if os.path.exists(video_path):
            return video_path, rotate_180
        if os.path.exists(name):
            return os.path.abspath(name), rotate_180
    return None, False


def is_pid_running(pid):
    try:
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if handle:
            exit_code = wintypes.DWORD()
            ok = ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
            ctypes.windll.kernel32.CloseHandle(handle)
            return bool(ok and exit_code.value == 259)  # STILL_ACTIVE
        return False
    except Exception:
        return False


def stop_wallpaper():
    log_message("Stop request received.")
    if os.path.exists(PID_PATH):
        try:
            with open(PID_PATH, "r") as f:
                pid = int(f.read().strip())
            if is_pid_running(pid):
                PROCESS_TERMINATE = 0x0001
                handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
                if handle:
                    ctypes.windll.kernel32.TerminateProcess(handle, 0)
                    ctypes.windll.kernel32.CloseHandle(handle)
                    log_message(f"Terminated running process with PID {pid}.")
                    print(f"Stopped live wallpaper process (PID {pid}).")
                else:
                    print(f"Could not open process {pid} to terminate.")
            else:
                print("Live wallpaper is not currently running.")
        except Exception as e:
            log_message(f"Error terminating previous process: {e}")
            print(f"Error stopping process: {e}")

        try:
            os.remove(PID_PATH)
        except Exception:
            pass
    else:
        print("No active PID file found. Live wallpaper is likely stopped.")


def find_desktop_target():
    progman = win32gui.FindWindow("Progman", None)
    if not progman:
        log_message("Progman window not found.")
        return None

    win32gui.SendMessageTimeout(progman, 0x052C, 0xD, 0x1, win32con.SMTO_NORMAL, 1000)
    win32gui.SendMessageTimeout(progman, 0x052C, 0, 0, win32con.SMTO_NORMAL, 1000)

    hwnd_icons = None
    workerw_windows = []

    def enum_cb(hwnd, extra):
        nonlocal hwnd_icons
        if win32gui.GetClassName(hwnd) == "WorkerW":
            workerw_windows.append(hwnd)
            if win32gui.FindWindowEx(hwnd, 0, "SHELLDLL_DefView", None):
                hwnd_icons = hwnd
        return True

    win32gui.EnumWindows(enum_cb, None)

    if hwnd_icons:
        try:
            idx = workerw_windows.index(hwnd_icons)
            if idx + 1 < len(workerw_windows):
                return ("workerw", workerw_windows[idx + 1], None)
        except ValueError:
            pass

        sibling = win32gui.FindWindowEx(0, hwnd_icons, "WorkerW", None)
        if sibling:
            return ("workerw", sibling, None)

    # Windows 11 24H2+ (raised desktop): create WS_EX_LAYERED child directly on Progman behind SHELLDLL_DefView
    shelldll = win32gui.FindWindowEx(progman, 0, "SHELLDLL_DefView", None)
    if shelldll:
        return ("progman_layered", progman, shelldll)

    for w in workerw_windows:
        if w != hwnd_icons:
            return ("workerw", w, None)

    return None


def register_window_class():
    def wnd_proc(hwnd, msg, wparam, lparam):
        if msg == win32con.WM_ERASEBKGND:
            return 1
        if msg == win32con.WM_DESTROY:
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)

    wc = win32gui.WNDCLASS()
    wc.lpszClassName = WND_CLASS_NAME
    wc.lpfnWndProc = wnd_proc
    wc.hInstance = win32api.GetModuleHandle(None)
    try:
        return win32gui.RegisterClass(wc)
    except win32gui.error:
        return WND_CLASS_NAME


def create_desktop_child_window(class_atom, width, height, target):
    mode, parent_hwnd, after_hwnd = target
    ex_style = win32con.WS_EX_NOACTIVATE
    if mode == "progman_layered":
        ex_style |= win32con.WS_EX_LAYERED

    style = (
        win32con.WS_CHILD
        | win32con.WS_VISIBLE
        | win32con.WS_CLIPSIBLINGS
        | win32con.WS_CLIPCHILDREN
    )

    hwnd = win32gui.CreateWindowEx(
        ex_style,
        class_atom,
        "LiveWallpaper",
        style,
        0,
        0,
        width,
        height,
        parent_hwnd,
        0,
        win32api.GetModuleHandle(None),
        None,
    )

    if mode == "progman_layered":
        ctypes.windll.user32.SetLayeredWindowAttributes(hwnd, 0, 255, win32con.LWA_ALPHA)
        win32gui.SetWindowPos(
            hwnd,
            after_hwnd,
            0,
            0,
            width,
            height,
            win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
        )
    else:
        win32gui.SetWindowPos(
            hwnd,
            win32con.HWND_TOP,
            0,
            0,
            width,
            height,
            win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
        )

    return hwnd


def create_startup_shortcut():
    try:
        startup_dir = os.path.join(
            os.environ["APPDATA"],
            r"Microsoft\Windows\Start Menu\Programs\Startup",
        )
        for old_name in ("LuffyLiveWallpaper.lnk", "HarryPotterLiveWallpaper.lnk"):
            old_shortcut_path = os.path.join(startup_dir, old_name)
            if os.path.exists(old_shortcut_path):
                try:
                    os.remove(old_shortcut_path)
                    log_message(f"Removed old startup shortcut: {old_shortcut_path}")
                except Exception:
                    pass

        shortcut_path = os.path.join(startup_dir, "LiveWallpaper.lnk")
        script_path = os.path.join(SCRIPT_DIR, "live_wallpaper.py")
        pythonw_path = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        if not os.path.exists(pythonw_path):
            pythonw_path = sys.executable

        shell = win32com.client.Dispatch("WScript.Shell")
        shortcut = shell.CreateShortCut(shortcut_path)
        shortcut.TargetPath = pythonw_path
        shortcut.Arguments = f'"{script_path}" /start'
        shortcut.WorkingDirectory = SCRIPT_DIR
        shortcut.Description = "Live Wallpaper Autostart"
        shortcut.IconLocation = pythonw_path
        shortcut.save()
        log_message(f"Created startup shortcut at: {shortcut_path}")
        print(f"Startup shortcut successfully created at: {shortcut_path}")
    except Exception as e:
        log_message(f"Failed to create startup shortcut: {e}")
        print(f"Failed to create startup shortcut: {e}")


def open_video_capture(video_path):
    # FFMPEG decodes mp4v/1080p at ~125+ FPS; MSMF is slower on mp4v
    cap = cv2.VideoCapture(video_path, cv2.CAP_FFMPEG)
    if not cap.isOpened():
        cap = cv2.VideoCapture(video_path)
    return cap


def calculate_scale_params(w, h, vw, vh):
    video_aspect = vw / vh
    screen_aspect = w / h
    if video_aspect > screen_aspect:
        nw = int(h * video_aspect)
        nh = h
        x_off = (w - nw) // 2
        y_off = 0
    else:
        nw = w
        nh = int(w / video_aspect)
        x_off = 0
        y_off = (h - nh) // 2
    return nw, nh, x_off, y_off


def run_wallpaper():
    log_message("Starting live wallpaper run routine.")

    # 1. Stop any existing wallpaper instance first
    if os.path.exists(PID_PATH):
        try:
            with open(PID_PATH, "r") as f:
                old_pid = int(f.read().strip())
            if old_pid != os.getpid() and is_pid_running(old_pid):
                log_message(f"Found active previous instance with PID {old_pid}. Terminating it.")
                PROCESS_TERMINATE = 0x0001
                handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, old_pid)
                if handle:
                    ctypes.windll.kernel32.TerminateProcess(handle, 0)
                    ctypes.windll.kernel32.CloseHandle(handle)
                    time.sleep(0.5)
        except Exception as e:
            log_message(f"Error checking/terminating previous PID: {e}")

    # 2. Save current PID
    try:
        with open(PID_PATH, "w") as f:
            f.write(str(os.getpid()))
    except Exception as e:
        log_message(f"Failed to save current PID: {e}")

    # 3. Find video path
    video_path, rotate_180 = get_video_spec()
    if not video_path:
        log_message(f"ERROR: Video file '{VIDEO_NAME}' not found.")
        print(f"Error: Video file '{VIDEO_NAME}' not found in '{SCRIPT_DIR}'")
        return
    log_message(f"Using video: {video_path} (rotate_180={rotate_180})")

    # 4. Identify desktop target hierarchy
    desktop_target = find_desktop_target()
    if not desktop_target:
        log_message("ERROR: Could not find desktop target window.")
        print("Error: Could not find Windows desktop target window.")
        return
    log_message(f"Desktop target identified: {desktop_target}")

    try:
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)  # ES_CONTINUOUS
    except Exception:
        pass

    width = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
    height = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
    log_message(f"Desktop resolution detected: {width}x{height}")

    class_atom = register_window_class()
    hwnd = create_desktop_child_window(class_atom, width, height, desktop_target)
    log_message(f"Created desktop child window HWND: {hwnd}")

    # 5. Open Video (prefer Windows Media Foundation hardware decode)
    cap = open_video_capture(video_path)
    if not cap.isOpened():
        log_message("ERROR: Failed to open video file.")
        win32gui.DestroyWindow(hwnd)
        return

    video_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    video_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    fps = cap.get(cv2.CAP_PROP_FPS)
    if fps <= 0:
        fps = 60.0
    frame_interval = 1.0 / fps
    log_message(f"Video dimensions: {video_w}x{video_h}, FPS: {fps}")

    new_w, new_h, x_offset, y_offset = calculate_scale_params(width, height, video_w, video_h)
    log_message(f"Scaling parameters calculated: scale={new_w}x{new_h}, offset=({x_offset}, {y_offset})")

    target_size_lock = threading.Lock()
    target_size = [new_w, new_h]
    stop_event = threading.Event()
    frame_queue = queue.Queue(maxsize=8)

    def decode_worker():
        nonlocal cap
        try:
            while not stop_event.is_set():
                ret, frame = cap.read()
                if not ret:
                    cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    ret, frame = cap.read()
                    if not ret:
                        cap.release()
                        cap = open_video_capture(video_path)
                        ret, frame = cap.read()
                        if not ret:
                            log_message("ERROR: Failed to read frame even after looping.")
                            break

                with target_size_lock:
                    tw, th = target_size[0], target_size[1]

                if (tw, th) != (video_w, video_h):
                    frame = cv2.resize(frame, (tw, th), interpolation=cv2.INTER_LINEAR)
                if rotate_180:
                    frame = cv2.rotate(frame, cv2.ROTATE_180)
                bgra = np.ascontiguousarray(cv2.cvtColor(frame, cv2.COLOR_BGR2BGRA))

                while not stop_event.is_set():
                    try:
                        frame_queue.put((tw, th, bgra), timeout=0.05)
                        break
                    except queue.Full:
                        continue
        finally:
            cap.release()

    decoder_thread = threading.Thread(target=decode_worker, daemon=True)
    decoder_thread.start()

    # Pre-buffer a few frames so initial playback doesn't stall waiting on the decoder
    prebuf_deadline = time.perf_counter() + 0.5
    while frame_queue.qsize() < 4 and time.perf_counter() < prebuf_deadline and decoder_thread.is_alive():
        time.sleep(0.005)

    bmi = BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.biWidth = new_w
    bmi.biHeight = -new_h  # Top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32

    # Enable 1 ms Windows timer precision for jitter-free 60 FPS pacing
    timer_set = False
    try:
        ctypes.windll.winmm.timeBeginPeriod(1)
        timer_set = True
    except Exception:
        pass

    last_parent_check = time.time()
    next_frame_time = None
    fps_window_start = None
    fps_frames = 0
    fps_logged = False

    log_message("Starting main video loop...")
    try:
        while win32gui.IsWindow(hwnd):
            win32gui.PumpWaitingMessages()
            current_time = time.time()

            # 1. Periodic self-healing checks (every 2 seconds)
            if current_time - last_parent_check > 2.0:
                last_parent_check = current_time

                cur_w = win32api.GetSystemMetrics(win32con.SM_CXSCREEN)
                cur_h = win32api.GetSystemMetrics(win32con.SM_CYSCREEN)
                if cur_w != width or cur_h != height:
                    width, height = cur_w, cur_h
                    log_message(f"Resolution change detected: {width}x{height}. Resizing window.")
                    new_w, new_h, x_offset, y_offset = calculate_scale_params(width, height, video_w, video_h)
                    with target_size_lock:
                        target_size[0] = new_w
                        target_size[1] = new_h
                    win32gui.SetWindowPos(
                        hwnd,
                        desktop_target[2] if desktop_target[0] == "progman_layered" else win32con.HWND_TOP,
                        0,
                        0,
                        width,
                        height,
                        win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
                    )

                mode, parent_hwnd, after_hwnd = desktop_target
                if not win32gui.IsWindow(parent_hwnd) or (after_hwnd and not win32gui.IsWindow(after_hwnd)):
                    log_message("Desktop target was destroyed. Re-acquiring target...")
                    new_target = find_desktop_target()
                    if new_target:
                        desktop_target = new_target
                        win32gui.DestroyWindow(hwnd)
                        hwnd = create_desktop_child_window(class_atom, width, height, desktop_target)
                        log_message(f"Recreated desktop child window HWND: {hwnd}")
                elif mode == "progman_layered" and win32gui.GetWindow(after_hwnd, win32con.GW_HWNDNEXT) != hwnd:
                    win32gui.SetWindowPos(
                        hwnd,
                        after_hwnd,
                        0,
                        0,
                        width,
                        height,
                        win32con.SWP_NOACTIVATE | win32con.SWP_SHOWWINDOW,
                    )

            # 2. Fetch pre-decoded frame
            try:
                fw, fh, bgra = frame_queue.get(timeout=0.05)
            except queue.Empty:
                if not decoder_thread.is_alive():
                    break
                continue

            if bmi.biWidth != fw or bmi.biHeight != -fh:
                bmi.biWidth = fw
                bmi.biHeight = -fh

            # 3. Blit to desktop child window
            hdc = win32gui.GetDC(hwnd)
            if hdc:
                try:
                    _SetDIBitsToDevice(
                        hdc,
                        x_offset,
                        y_offset,
                        fw,
                        fh,
                        0,
                        0,
                        0,
                        fh,
                        ctypes.c_void_p(bgra.ctypes.data),
                        ctypes.byref(bmi),
                        0,
                    )
                finally:
                    win32gui.ReleaseDC(hwnd, hdc)

            # 4. Precise 1ms-resolution frame pacing without busy-wait CPU spin
            now = time.perf_counter()
            if next_frame_time is None:
                next_frame_time = now
                fps_window_start = now
            else:
                fps_frames += 1
                if not fps_logged and fps_frames == 120:
                    elapsed_fps = now - fps_window_start
                    if elapsed_fps > 0:
                        log_message(f"Measured initial playback rate: {fps_frames / elapsed_fps:.2f} FPS")
                    fps_logged = True

            next_frame_time += frame_interval
            remaining = next_frame_time - time.perf_counter()
            if remaining > 0.001:
                time.sleep(remaining - 0.0005)
            elif remaining < -0.1:
                next_frame_time = time.perf_counter()
    finally:
        stop_event.set()
        decoder_thread.join(timeout=1.0)
        if timer_set:
            try:
                ctypes.windll.winmm.timeEndPeriod(1)
            except Exception:
                pass
        if win32gui.IsWindow(hwnd):
            win32gui.DestroyWindow(hwnd)
        log_message("Live wallpaper terminated clean.")
        try:
            os.remove(PID_PATH)
        except Exception:
            pass


def main():
    try:
        log_message(f"Wallpaper script initialized with args: {sys.argv}")
        action = "/start"
        if len(sys.argv) > 1:
            action = sys.argv[1].lower()

        if action == "/stop":
            stop_wallpaper()
        elif action == "/status":
            if os.path.exists(PID_PATH):
                with open(PID_PATH, "r") as f:
                    pid = int(f.read().strip())
                if is_pid_running(pid):
                    print(f"Live Wallpaper is RUNNING (PID {pid}).")
                else:
                    print("Live Wallpaper is NOT running (orphaned PID file).")
            else:
                print("Live Wallpaper is NOT running.")
        elif action == "/shortcut":
            create_startup_shortcut()
        elif action in ("/start", "/run"):
            create_startup_shortcut()
            run_wallpaper()
        else:
            print(f"Unknown option: {action}")
            print("Usage: python live_wallpaper.py [/start | /stop | /status | /shortcut]")

    except Exception as e:
        log_message(f"CRITICAL EXCEPTION in main: {str(e)}\n{traceback.format_exc()}")
        print(f"Critical error: {e}")


if __name__ == "__main__":
    main()
