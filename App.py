import errno
import hashlib
import json
import logging
import os
import re
import shutil
import socket
import sys
import subprocess
import threading
import time
import uuid
import webbrowser
import zipfile
from urllib.parse import unquote

from flask import Flask, Response, abort, jsonify, render_template, request, send_from_directory, stream_with_context

from qr import qr_console, qr_svg

# ----------------------------- تنظیمات -----------------------------
# پوشه‌ی ذخیره پیش‌فرض ندارد: کاربر از داخل پنجره‌ی برنامه انتخاب می‌کند و انتخابش
# در فایل تنظیمات (CONFIG_PATH) به خاطر سپرده می‌شود. (متغیر محیطی SHARE_DIR اختیاری است.)
UPLOAD_FOLDER = None
CONFIG_PATH = os.path.join(os.environ.get('APPDATA') or os.path.expanduser('~'),
                           'UnKnOwN FileSharing', 'config.json')
PORT = int(os.environ.get('SHARE_PORT', '5000'))
TITLE = '#UnKnOwN File Sharing'
WINDOW_SIZE = (540, 800)

GB = 1024 ** 3
MAX_FILE_SIZE = 10 * GB         # حداکثر حجم هر فایل
MAX_BATCH_SIZE = 20 * GB        # حداکثر مجموع حجم فایل‌های یک نوبت آپلود
DISK_MARGIN = 200 * 1024 ** 2   # این مقدار فضای خالی همیشه روی دیسک باقی بماند
CHUNK_SIZE = 1024 * 1024
TMP_SUFFIX = '.uploading'          # فایل نیمه‌کاره (قابل ادامه)
META_SUFFIX = TMP_SUFFIX + '.meta' # اطلاعات فایل نیمه‌کاره (نام و حجم کل)
# -------------------------------------------------------------------

app = Flask(__name__)
WINDOW = None  # پنجره‌ی pywebview (برای دیالوگ انتخاب پوشه)

_INVALID_CHARS = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {f'COM{i}' for i in range(1, 10)} | {f'LPT{i}' for i in range(1, 10)}


def load_config():
    try:
        with open(CONFIG_PATH, encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_config(data):
    cfg = load_config()
    cfg.update(data)  # فقط کلیدهای داده‌شده عوض می‌شود
    try:
        os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
        with open(CONFIG_PATH, 'w', encoding='utf-8') as f:
            json.dump(cfg, f, ensure_ascii=False)
    except OSError:
        pass


def set_folder(path, remember=True):
    """پوشه را اعتبارسنجی می‌کند (وجود + امکان نوشتن) و به‌عنوان مقصد ذخیره می‌گذارد."""
    global UPLOAD_FOLDER
    path = os.path.abspath(path)
    if not os.path.isdir(path):
        raise OSError('این پوشه وجود ندارد.')
    probe = os.path.join(path, f'.{uuid.uuid4().hex}{TMP_SUFFIX}')
    try:
        with open(probe, 'wb'):
            pass
        os.remove(probe)
    except OSError:
        raise OSError('در این پوشه اجازه‌ی نوشتن وجود ندارد.')
    UPLOAD_FOLDER = path
    if remember:
        save_config({'folder': path})


def init_folder():
    env = os.environ.get('SHARE_DIR')
    saved = env or load_config().get('folder')
    if saved and os.path.isdir(saved):
        try:
            set_folder(saved, remember=not env)
        except OSError:
            pass


def pick_folder_dialog():
    if WINDOW is not None:
        import webview
        kind = webview.FileDialog.FOLDER if hasattr(webview, 'FileDialog') else webview.FOLDER_DIALOG
        res = WINDOW.create_file_dialog(kind, directory=UPLOAD_FOLDER or '')
        return res[0] if res else None
    code = ("import tkinter as tk;from tkinter import filedialog as f;r=tk.Tk();r.withdraw();"
            "r.attributes('-topmost',True);print(f.askdirectory(),end='')")
    flags = 0x08000000 if os.name == 'nt' else 0  # CREATE_NO_WINDOW
    out = subprocess.run([sys.executable, '-c', code], capture_output=True, text=True,
                         creationflags=flags).stdout.strip()
    return out or None


def need_folder():
    return error('پوشه‌ی ذخیره هنوز در برنامه‌ی کامپیوتر انتخاب نشده است.', 409)


# ---------------------------- فایروال ویندوز ----------------------------
FW_RULE = f'UnKnOwN File Sharing (TCP {PORT}, all networks)'
FW_RULE_OLD = f'UnKnOwN File Sharing (TCP {PORT})'  # نسخه‌ی قبلی که فقط Private/Domain بود
FIREWALL = {'status': 'checking' if os.name == 'nt' else 'na'}  # checking|asking|ok|denied|na
_NO_WINDOW = 0x08000000


def fw_rule_exists():
    r = subprocess.run(['netsh', 'advfirewall', 'firewall', 'show', 'rule', f'name={FW_RULE}'],
                       capture_output=True, creationflags=_NO_WINDOW)
    return r.returncode == 0


def fw_ensure():
    """اگر قانون پورت وجود نداشت، با اجازه‌ی UAC یک‌بار آن را به فایروال اضافه می‌کند."""
    if os.name != 'nt':
        return
    try:
        FIREWALL['status'] = 'checking'
        if fw_rule_exists():
            FIREWALL['status'] = 'ok'
            return
        import ctypes
        FIREWALL['status'] = 'asking'
        fw = 'netsh advfirewall firewall'
        params = (f'/c {fw} delete rule name="{FW_RULE_OLD}" & '
                  f'{fw} add rule name="{FW_RULE}" dir=in action=allow '
                  f'protocol=TCP localport={PORT} profile=any')
        if ctypes.windll.shell32.ShellExecuteW(None, 'runas', 'cmd.exe', params, None, 0) <= 32:
            FIREWALL['status'] = 'denied'  # کاربر UAC را رد کرد
            return
        for _ in range(40):
            time.sleep(0.5)
            if fw_rule_exists():
                FIREWALL['status'] = 'ok'
                return
        FIREWALL['status'] = 'denied'
    except Exception:
        FIREWALL['status'] = 'denied'


def clean_name(name):
    """Make a client-supplied file name safe, keeping Persian letters intact."""
    name = (name or '').replace('\\', '/').split('/')[-1]
    name = _INVALID_CHARS.sub('_', name).strip().rstrip('. ')
    if not name:
        name = 'file'
    stem, ext = os.path.splitext(name)
    if stem.upper() in _RESERVED:
        name = '_' + name
    if len(name) > 200:
        stem, ext = os.path.splitext(name)
        name = stem[:200 - len(ext)] + ext
    if name.lower().endswith((TMP_SUFFIX, META_SUFFIX)):
        name += '_'
    return name


def unique_name(name):
    stem, ext = os.path.splitext(name)
    candidate, n = name, 1
    while os.path.exists(os.path.join(UPLOAD_FOLDER, candidate)):
        candidate = f'{stem} ({n}){ext}'
        n += 1
    return candidate


def free_space():
    return shutil.disk_usage(UPLOAD_FOLDER).free


def lan_ip():
    """Best guess of this PC's address on the local network."""
    for target in ('8.8.8.8', '10.255.255.255'):
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect((target, 1))  # no packet is actually sent
            ip = s.getsockname()[0]
            if ip and not ip.startswith('127.'):
                return ip
        except OSError:
            pass
        finally:
            s.close()
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if not ip.startswith(('127.', '169.254.')):
                return ip
    except OSError:
        pass
    return '127.0.0.1'


def server_url():
    return f'http://{lan_ip()}:{PORT}/'


def error(message, status):
    return jsonify(ok=False, error=message), status


# ------------------- پیگیری انتقال‌های در حال انجام -------------------
TRANSFERS = {}
TRANSFERS_LOCK = threading.Lock()
KEEP_FINISHED = 15  # تعداد انتقال‌های پایان‌یافته‌ای که در پنجره نگه داشته می‌شود


def transfer_start(name, size, ip, received=0):
    tid = uuid.uuid4().hex
    now = time.monotonic()
    with TRANSFERS_LOCK:
        TRANSFERS[tid] = {
            'id': tid, 'name': name, 'size': size, 'received': received, 'ip': ip,
            'status': 'active', 'speed': 0.0,
            'started': now, 'ended': None, '_mark_t': now, '_mark_b': received,
        }
    return tid


def transfer_progress(tid, received):
    now = time.monotonic()
    with TRANSFERS_LOCK:
        t = TRANSFERS.get(tid)
        if not t:
            return
        t['received'] = received
        dt = now - t['_mark_t']
        if dt >= 0.5:  # سرعت لحظه‌ای با میانگین هموار
            inst = (received - t['_mark_b']) / dt
            t['speed'] = inst if t['speed'] == 0 else 0.6 * t['speed'] + 0.4 * inst
            t['_mark_t'], t['_mark_b'] = now, received


def transfer_finish(tid, status, received=None):
    now = time.monotonic()
    with TRANSFERS_LOCK:
        t = TRANSFERS.get(tid)
        if not t:
            return
        if received is not None:
            t['received'] = received
        t['status'], t['ended'], t['speed'] = status, now, 0.0
        done = sorted((x for x in TRANSFERS.values() if x['ended'] is not None),
                      key=lambda x: x['ended'], reverse=True)
        for old in done[KEEP_FINISHED:]:
            TRANSFERS.pop(old['id'], None)


WINDOW_KEY = uuid.uuid4().hex  # کلید تصادفی؛ فقط پنجره‌ی برنامه آن را می‌داند
_LOOPBACK = {'127.0.0.1', '::1', '::ffff:127.0.0.1', 'localhost'}


def only_local():
    """فقط خود برنامه: یا از خود کامپیوتر، یا با کلید پنجره."""
    if request.remote_addr in _LOOPBACK or request.args.get('k') == WINDOW_KEY:
        return
    abort(404)


def remove_quietly(path):
    try:
        os.remove(path)
    except OSError:
        pass



# ------------------- فایل‌های نیمه‌کاره (ادامه‌ی آپلود) -------------------
PARTS_LOCK = threading.Lock()
PART_ACTIVE = set()   # شناسه‌ی آپلودهایی که همین الان در حال نوشتن‌اند
SHUTDOWN = threading.Event()  # برنامه در حال بسته‌شدن با «حذف نیمه‌کاره‌ها» است
LAST_SEEN = 0.0       # آخرین باری که پنجره‌ی برنامه به سرور سر زد
CLOSE_HINT = 0.0      # آخرین باری که پنجره گفت «دارم بسته می‌شوم»


def part_id(fid):
    return hashlib.sha1(fid.encode('utf-8')).hexdigest()[:32]


def part_path(h):
    return os.path.join(UPLOAD_FOLDER, f'.{h}{TMP_SUFFIX}')


def meta_path(h):
    return os.path.join(UPLOAD_FOLDER, f'.{h}{META_SUFFIX}')


def read_meta(h):
    try:
        with open(meta_path(h), encoding='utf-8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def write_meta(h, name, total):
    try:
        with open(meta_path(h), 'w', encoding='utf-8') as f:
            json.dump({'name': name, 'total': total}, f, ensure_ascii=False)
    except OSError:
        pass


def drop_part(h):
    remove_quietly(part_path(h))
    remove_quietly(meta_path(h))


def list_partials():
    """[(hash, size, name, total)] همه‌ی فایل‌های نیمه‌کاره‌ی پوشه."""
    out = []
    if not UPLOAD_FOLDER:
        return out
    try:
        entries = list(os.scandir(UPLOAD_FOLDER))
    except OSError:
        return out
    for e in entries:
        n = e.name
        if n.startswith('.') and n.endswith(TMP_SUFFIX):
            h = n[1:-len(TMP_SUFFIX)]
            try:
                size = e.stat().st_size
            except OSError:
                continue
            m = read_meta(h)
            out.append((h, size, m.get('name') or '?', m.get('total') or 0))
    return out


def part_offset(fid, total):
    """چند بایت از این فایل قبلاً روی دیسک رسیده (۰ اگر چیزی نیست یا نامطابق است)."""
    if not fid or not UPLOAD_FOLDER:
        return 0
    h = part_id(fid)
    try:
        size = os.path.getsize(part_path(h))
    except OSError:
        return 0
    if read_meta(h).get('total') != total or size > total:
        drop_part(h)  # مال فایل دیگری بوده یا خراب است
        return 0
    return size


# ------------------------------ صفحات ------------------------------
def saved_theme():
    """تمی که روی کامپیوتر انتخاب شده؛ پیش‌فرض: شیشه‌ی مایع تیره."""
    theme = load_config().get('theme')
    return theme if theme in ('dark', 'light') else 'dark'


@app.get('/')
def index():
    return render_template('upload.html', theme=saved_theme())


@app.get('/qr')
def qr_page():
    url = server_url()
    return render_template('qr.html', url=url, svg=qr_svg(url), theme=saved_theme())


@app.get('/desktop')
def desktop_page():
    """صفحه‌ی داخل پنجره‌ی برنامه (فقط از خود کامپیوتر در دسترس است)."""
    only_local()
    url = server_url()
    return render_template('desktop.html', url=url, svg=qr_svg(url), key=WINDOW_KEY, theme=saved_theme())


# ------------------------------- API -------------------------------
@app.get('/api/transfers')
def api_transfers():
    global LAST_SEEN
    only_local()
    LAST_SEEN = time.monotonic()
    now = time.monotonic()
    with TRANSFERS_LOCK:
        rows = [dict(t) for t in TRANSFERS.values()]
    out = []
    for t in rows:
        end = t['ended'] if t['ended'] is not None else now
        out.append({
            'id': t['id'], 'name': t['name'], 'size': t['size'], 'received': t['received'],
            'ip': t['ip'], 'status': t['status'], 'speed': t['speed'],
            'elapsed': max(0.0, end - t['started']),
            'age': None if t['ended'] is None else now - t['ended'],
            'order': t['started'],
        })
    active = sorted((t for t in out if t['status'] == 'active'), key=lambda t: t['order'])
    finished = sorted((t for t in out if t['status'] != 'active'), key=lambda t: t['age'])
    return jsonify(active=active, finished=finished, folder=UPLOAD_FOLDER,
                   firewall=FIREWALL['status'], port=PORT)


@app.post('/api/window/closing')
def api_window_closing():
    """پنجره موقع بسته‌شدن خبر می‌دهد (برای حالتی که pywebview نصب نیست)."""
    global CLOSE_HINT
    only_local()
    CLOSE_HINT = time.monotonic()
    return ('', 204)


@app.post('/api/folder/choose')
def api_folder_choose():
    only_local()
    with TRANSFERS_LOCK:
        busy = any(t['status'] == 'active' for t in TRANSFERS.values())
    if busy:
        return error('تا پایان دریافت‌های جاری صبر کنید، بعد پوشه را تغییر دهید.', 409)
    path = pick_folder_dialog()
    if not path:
        return jsonify(ok=True, changed=False, folder=UPLOAD_FOLDER)
    try:
        set_folder(path)
    except OSError as e:
        return error(str(e), 400)
    return jsonify(ok=True, changed=True, folder=UPLOAD_FOLDER)


@app.post('/api/theme')
def api_theme():
    only_local()
    t = request.args.get('t')
    if t not in ('dark', 'light'):
        return error('ظاهر نامعتبر است.', 400)
    save_config({'theme': t})
    return jsonify(ok=True, theme=t)


@app.post('/api/firewall/retry')
def api_firewall_retry():
    only_local()
    if FIREWALL['status'] in ('denied',):
        threading.Thread(target=fw_ensure, daemon=True).start()
    return jsonify(ok=True)


@app.get('/api/files')
def api_files():
    if not UPLOAD_FOLDER:
        return need_folder()
    items = []
    with os.scandir(UPLOAD_FOLDER) as entries:
        for e in entries:
            try:
                if e.name.endswith((TMP_SUFFIX, META_SUFFIX)) or not e.is_file():
                    continue
                st = e.stat()
            except OSError:
                continue
            items.append({'name': e.name, 'size': st.st_size, 'mtime': st.st_mtime})
    items.sort(key=lambda i: i['mtime'], reverse=True)
    return jsonify(files=items, free=free_space())


@app.post('/api/check')
def api_check():
    """Called before uploading: limits, free disk space and duplicate names."""
    if not UPLOAD_FOLDER:
        return need_folder()
    payload = request.get_json(silent=True) or {}
    names, sizes, ids = [], [], []
    for f in payload.get('files') or []:
        try:
            size = max(0, int(f.get('size', 0)))
        except (TypeError, ValueError, AttributeError):
            size = 0
        names.append(clean_name(str(f.get('name', ''))))
        sizes.append(size)
        ids.append(str(f.get('id') or ''))

    seen, conflicts = set(), []
    for i, name in enumerate(names):
        key = name.casefold()
        if key in seen or os.path.exists(os.path.join(UPLOAD_FOLDER, name)):
            conflicts.append(i)
        seen.add(key)

    return jsonify(
        names=names,
        offsets=[part_offset(i, s) for i, s in zip(ids, sizes)],
        total=sum(sizes),
        too_big=[i for i, s in enumerate(sizes) if s > MAX_FILE_SIZE],
        conflicts=conflicts,
        free=free_space(),
        limits={'file': MAX_FILE_SIZE, 'batch': MAX_BATCH_SIZE, 'margin': DISK_MARGIN},
    )


@app.post('/api/upload')
def api_upload():
    """یک فایل در هر درخواست؛ بدنه مستقیم روی دیسک نوشته می‌شود.
    اگر ارسال نیمه‌کاره قطع شود، بخش رسیده نگه داشته می‌شود و آپلود بعدی از همان‌جا ادامه می‌یابد."""
    if not UPLOAD_FOLDER:
        return need_folder()
    name = clean_name(unquote(request.headers.get('X-File-Name', '')))
    mode = request.headers.get('X-On-Conflict', 'rename')  # replace | rename
    fid = unquote(request.headers.get('X-File-Id', ''))
    size = request.content_length  # بایت‌هایی که در همین درخواست می‌آید
    if size is None:
        return error('اندازه‌ی فایل مشخص نیست.', 411)
    try:
        offset = max(0, int(request.headers.get('X-Upload-Offset', '0')))
        total = int(request.headers.get('X-Total-Size', offset + size))
    except ValueError:
        return error('سرآیند نامعتبر است.', 400)
    if total > MAX_FILE_SIZE:
        return error('حجم فایل بیشتر از حد مجاز است.', 413)
    if offset + size != total:
        return error('اندازه‌ی ارسالی با حجم کل نمی‌خواند.', 400)
    if size + DISK_MARGIN > free_space():
        return error('فضای خالی دیسک کافی نیست.', 507)

    resumable = bool(fid)
    h = part_id(fid) if resumable else uuid.uuid4().hex
    with PARTS_LOCK:
        if h in PART_ACTIVE:
            return error('همین فایل هم‌اکنون در حال دریافت است.', 409)
        PART_ACTIVE.add(h)
    tid = None
    status = 'error'
    received = 0
    try:
        have = part_offset(fid, total) if resumable else 0
        if offset != have:  # کلاینت باید از نقطه‌ی واقعی ادامه دهد
            return jsonify(ok=False, error='نقطه‌ی ادامه با سرور نمی‌خواند.', have=have), 409

        tmp = part_path(h)
        if offset == 0:
            write_meta(h, name, total)
        tid = transfer_start(name, total, request.remote_addr or '?', received=offset)
        try:
            with open(tmp, 'ab' if offset else 'wb') as out:
                while True:
                    if SHUTDOWN.is_set():
                        raise ValueError('shutting down')
                    chunk = request.stream.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    out.write(chunk)
                    received += len(chunk)
                    transfer_progress(tid, offset + received)
            if received != size:
                raise ValueError('incomplete upload')

            target = os.path.join(UPLOAD_FOLDER, name)
            if os.path.isdir(target) or (os.path.exists(target) and mode != 'replace'):
                name = unique_name(name)
                target = os.path.join(UPLOAD_FOLDER, name)
            os.replace(tmp, target)
            remove_quietly(meta_path(h))
            status = 'done'
        except PermissionError:
            if not resumable:
                drop_part(h)
            return error('فایل مقصد در حال استفاده است یا اجازه‌ی نوشتن وجود ندارد.', 403)
        except OSError as e:
            if not resumable:
                drop_part(h)
            if e.errno == errno.ENOSPC:
                return error('فضای خالی دیسک تمام شد.', 507)
            return error(f'خطا در ذخیره‌ی فایل: {e}', 500)
        except Exception:
            if not resumable:
                drop_part(h)
            return error('ارسال فایل ناقص ماند.', 400)
    finally:
        with PARTS_LOCK:
            PART_ACTIVE.discard(h)
        if tid:
            transfer_finish(tid, status, offset + received)

    return jsonify(ok=True, name=name, size=total)


class _ZipSink:
    """مقصد نوشتن zip که فقط بایت‌ها را جمع می‌کند تا یکی‌یکی برای کلاینت فرستاده شوند."""

    def __init__(self):
        self.chunks, self.pos = [], 0

    def write(self, b):
        self.chunks.append(bytes(b))
        self.pos += len(b)
        return len(b)

    def flush(self):
        pass

    def tell(self):
        return self.pos

    def take(self):
        data, self.chunks = b''.join(self.chunks), []
        return data


def zip_stream(items):
    """فایل‌ها را بدون فشرده‌سازی و بدون فایل موقت، همان‌طور که خوانده می‌شوند داخل zip می‌ریزد."""
    sink = _ZipSink()
    with zipfile.ZipFile(sink, 'w', zipfile.ZIP_STORED, allowZip64=True) as zf:
        for name, path in items:
            try:
                st = os.stat(path)
                src = open(path, 'rb')
            except OSError:
                continue
            info = zipfile.ZipInfo(name, date_time=time.localtime(max(st.st_mtime, 315532800))[:6])
            info.compress_type = zipfile.ZIP_STORED
            with src, zf.open(info, 'w', force_zip64=True) as dst:
                while True:
                    chunk = src.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    dst.write(chunk)
                    data = sink.take()
                    if data:
                        yield data
    data = sink.take()
    if data:
        yield data


@app.post('/api/download-zip')
def api_download_zip():
    """دانلود چند فایل انتخاب‌شده در قالب یک zip (فرم POST با فیلدهای تکراری f)."""
    if not UPLOAD_FOLDER:
        return need_folder()
    items, seen = [], set()
    for n in request.form.getlist('f'):
        if n in seen or n != os.path.basename(n) or n.endswith((TMP_SUFFIX, META_SUFFIX)):
            continue
        seen.add(n)
        path = os.path.join(UPLOAD_FOLDER, n)
        if os.path.isfile(path):
            items.append((n, path))
    if not items:
        return error('فایلی برای دانلود پیدا نشد.', 404)
    zname = time.strftime('files-%Y%m%d-%H%M%S.zip')
    return Response(stream_with_context(zip_stream(items)), mimetype='application/zip',
                    headers={'Content-Disposition': f'attachment; filename="{zname}"',
                             'Cache-Control': 'no-store'})


@app.get('/files/<path:filename>')
def download_file(filename):
    if not UPLOAD_FOLDER or filename.endswith((TMP_SUFFIX, META_SUFFIX)):
        return error('پیدا نشد.', 404)
    return send_from_directory(UPLOAD_FOLDER, filename, as_attachment=request.args.get('dl') == '1')


# ------------------------- پرسش موقع بستن برنامه -------------------------
def ask_keep_or_delete(parts, can_cancel):
    """ارور ویندوز با دو گزینه: بله = نگه دار، خیر = حذف. (انصراف = بسته نشود)"""
    total = sum(p[1] for p in parts)
    busy = bool(PART_ACTIVE)
    text = (f'{len(parts)} فایل نیمه‌کاره (جمعاً {total / 1024 ** 2:.1f} مگابایت) از آپلودهای ناتمام روی دیسک مانده است.'
            + ('\nهم‌اکنون یک دریافت هم در جریان است و با بستن برنامه قطع می‌شود.' if busy else '')
            + '\n\nبله  ←  نگهشان دارم تا دفعه‌ی بعد آپلود از همان‌جا ادامه پیدا کند'
            + '\nخیر  ←  همه‌ی نیمه‌کاره‌ها حذف شوند'
            + ('\nانصراف  ←  برنامه بسته نشود' if can_cancel else ''))
    if os.name != 'nt':
        print(text, file=sys.stderr)
        return 'keep'
    import ctypes
    # MB_ICONERROR | YESNO(CANCEL) | MB_TOPMOST | MB_RIGHT | MB_RTLREADING
    flags = 0x10 | (0x3 if can_cancel else 0x4) | 0x40000 | 0x80000 | 0x100000
    r = ctypes.windll.user32.MessageBoxW(0, text, TITLE, flags)
    return {6: 'keep', 7: 'discard'}.get(r, 'cancel')


def discard_partials():
    """نیمه‌کاره‌ها را پاک می‌کند؛ اگر دریافتی در جریان است اول متوقفش می‌کند."""
    SHUTDOWN.set()
    for _ in range(40):  # حداکثر ~۴ ثانیه صبر تا نوشتن‌های جاری تمام شود
        with PARTS_LOCK:
            if not PART_ACTIVE:
                break
        time.sleep(0.1)
    for h, *_ in list_partials():
        drop_part(h)


def confirm_close(can_cancel=True):
    """True یعنی برنامه می‌تواند بسته شود."""
    if not UPLOAD_FOLDER:
        return True
    parts = list_partials()
    if not parts:
        return True
    choice = ask_keep_or_delete(parts, can_cancel)
    if choice == 'cancel':
        return False
    if choice == 'discard':
        discard_partials()
    return True


# ------------------------------ اجرا ------------------------------
def print_banner(url):
    if sys.stdout is None:  # اجرا با pythonw (بدون کنسول)
        return
    try:
        sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    except Exception:
        pass
    print()
    print('Scan this QR code with your phone to open the upload page:')
    print()
    print(qr_console(url))
    print()
    print(f'  {url}')
    print(f'  Files are saved in: {UPLOAD_FOLDER or "(not chosen yet)"}')
    print()


def start_server():
    from werkzeug.serving import make_server
    logging.getLogger('werkzeug').setLevel(logging.ERROR)
    srv = make_server('0.0.0.0', PORT, app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()


def show_error(text):
    if os.name == 'nt':
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, text, TITLE, 0x10)
    else:
        print(text, file=sys.stderr)


def set_window_icon():
    """آیکن پنجره و نوار وظیفه (ویندوز)."""
    if os.name != 'nt':
        return
    try:
        import ctypes
        u = ctypes.windll.user32
        ico = os.path.join(app.static_folder, 'logo.ico')
        for _ in range(50):  # منتظر ساخته‌شدن پنجره
            hwnd = u.FindWindowW(None, TITLE)
            if hwnd:
                break
            time.sleep(0.1)
        else:
            return
        for kind, px in ((0, 16), (1, 32)):  # ICON_SMALL / ICON_BIG
            h = u.LoadImageW(None, ico, 1, px, px, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
            u.SendMessageW(hwnd, 0x80, kind, h)  # WM_SETICON
    except Exception:
        pass


def open_edge_app(url):
    """راه‌ی جایگزین اگر pywebview نصب نبود: پنجره‌ی مستقل Edge/Chrome بدون نوار آدرس."""
    roots = [os.environ.get(k, '') for k in ('PROGRAMFILES(X86)', 'PROGRAMFILES', 'LOCALAPPDATA')]
    cands = [shutil.which('msedge'), shutil.which('chrome')]
    for r in roots:
        cands += [os.path.join(r, 'Microsoft', 'Edge', 'Application', 'msedge.exe'),
                  os.path.join(r, 'Google', 'Chrome', 'Application', 'chrome.exe')]
    for exe in cands:
        if exe and os.path.exists(exe):
            subprocess.Popen([exe, f'--app={url}', f'--window-size={WINDOW_SIZE[0]},{WINDOW_SIZE[1]}'])
            return True
    return False


def wait_until_window_closed():
    """بدون pywebview: وقتی پنجره بسته شد (و دوباره باز/رفرش نشد) می‌پرسد و خارج می‌شود."""
    global CLOSE_HINT
    try:
        while True:
            time.sleep(1)
            now = time.monotonic()
            if CLOSE_HINT and now - CLOSE_HINT > 4 and LAST_SEEN < CLOSE_HINT:
                if confirm_close(False):
                    return
                CLOSE_HINT = 0.0
    except KeyboardInterrupt:
        confirm_close(False)


def main():
    global WINDOW
    init_folder()
    try:
        start_server()
    except OSError:
        show_error(f'پورت {PORT} در حال استفاده است. شاید برنامه از قبل باز است.')
        return
    threading.Thread(target=fw_ensure, daemon=True).start()
    print_banner(server_url())

    local = f'http://127.0.0.1:{PORT}/desktop?k={WINDOW_KEY}'
    try:
        import webview
    except ImportError:
        webview = None

    if webview:
        WINDOW = webview.create_window(TITLE, local, width=WINDOW_SIZE[0], height=WINDOW_SIZE[1],
                              min_size=(420, 560))
        closing = threading.Lock()

        def on_closing():
            if not closing.acquire(blocking=False):  # جلوگیری از پرسش دوباره
                return False
            try:
                return True if confirm_close(True) else False  # False = بسته نشود
            finally:
                closing.release()

        WINDOW.events.closing += on_closing
        webview.start(set_window_icon)  # با بسته‌شدن پنجره، برنامه تمام می‌شود
    else:
        if not open_edge_app(local):
            webbrowser.open(local)
        wait_until_window_closed()


if __name__ == '__main__':
    try:
        main()
    finally:
        os._exit(0)
