(() => {
    'use strict';

    const $ = (id) => document.getElementById(id);
    const fileInput = $('fileInput');
    const queueEl = $('queue');
    const uploadBtn = $('uploadButton');
    const cancelBtn = $('cancelButton');
    const statusEl = $('status');
    const overallEl = $('overall');
    const overallFill = $('overallFill');
    const overallText = $('overallText');
    const listEl = $('fileList');
    const diskEl = $('diskInfo');
    const dlg = $('dupDialog');

    const queue = [];          // { file, el, bar, fill, stateEl, state }
    let running = false;
    let cancelled = false;
    let currentXhr = null;

    // ------------------------------------------------------------ helpers
    // keeps numbers like "9.98 GB" in left-to-right order inside Persian sentences
    const ltr = (text) => '\u2066' + text + '\u2069';

    function fmt(n) {
        const units = ['B', 'KB', 'MB', 'GB', 'TB'];
        let i = 0;
        while (n >= 1024 && i < units.length - 1) { n /= 1024; i++; }
        return ltr((i === 0 ? String(n) : n.toFixed(2)) + ' ' + units[i]);
    }

    function fmtDate(ts) {
        const d = new Date(ts * 1000);
        const p = (v) => String(v).padStart(2, '0');
        return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
    }

    function setStatus(text, kind = 'info') {
        statusEl.textContent = text;
        statusEl.dataset.kind = kind;
    }

    function setItemState(item, state, text) {
        item.state = state;
        item.el.dataset.state = state;
        item.stateEl.textContent = text || '';
    }

    function setUiBusy(busy) {
        uploadBtn.disabled = busy;
        fileInput.disabled = busy;
        cancelBtn.hidden = !busy;
        queue.forEach((q) => { q.removeBtn.disabled = busy; });
    }

    // شناسه‌ی فایل برای ادامه‌ی آپلود: همان فایل = همان نام + حجم + تاریخ تغییر
    const fileId = (f) => `${f.name}|${f.size}|${f.lastModified}`;

    function sameFile(a, b) {
        return a.name === b.name && a.size === b.size && a.lastModified === b.lastModified;
    }

    // ------------------------------------------------------- selected files
    function addItem(file) {
        const li = document.createElement('li');
        li.className = 'q-item';
        li.innerHTML =
            '<div class="q-top"><span class="q-name"></span><span class="q-size"></span>' +
            '<button type="button" class="q-remove" title="حذف از فهرست" aria-label="حذف از فهرست">✕</button></div>' +
            '<div class="bar" hidden><div class="bar-fill"></div></div>' +
            '<div class="q-state"></div>';
        li.querySelector('.q-name').textContent = file.name;
        li.querySelector('.q-size').textContent = fmt(file.size);

        const item = {
            file,
            el: li,
            bar: li.querySelector('.bar'),
            fill: li.querySelector('.bar-fill'),
            stateEl: li.querySelector('.q-state'),
            removeBtn: li.querySelector('.q-remove'),
            state: 'pending',
        };
        li.dataset.state = 'pending';
        item.removeBtn.addEventListener('click', () => {
            if (running) return;
            li.remove();
            queue.splice(queue.indexOf(item), 1);
        });
        queue.push(item);
        queueEl.appendChild(li);
    }

    fileInput.addEventListener('change', () => {
        if (running) return;
        const picked = Array.from(fileInput.files);
        fileInput.value = '';
        // rows of a previous round (done / failed / skipped) are cleared first
        for (let i = queue.length - 1; i >= 0; i--) {
            if (queue[i].state === 'done' || queue[i].state === 'skipped') {
                queue[i].el.remove();
                queue.splice(i, 1);
            }
        }
        overallEl.hidden = true;
        for (const f of picked) {
            if (!queue.some((q) => sameFile(q.file, f))) addItem(f);
        }
        setStatus('');
    });

    // ------------------------------------------------------ duplicate dialog
    function askConflict(name, remaining) {
        return new Promise((resolve) => {
            $('dupName').textContent = name;
            $('dupAll').checked = false;
            $('dupAllRow').hidden = remaining <= 0;
            dlg.onclick = (e) => {
                const action = e.target.dataset && e.target.dataset.action;
                if (!action) return;
                dlg.close();
                resolve({ action, all: $('dupAll').checked });
            };
            dlg.oncancel = () => resolve({ action: 'cancel', all: false }); // Esc key
            dlg.showModal();
        });
    }

    // ------------------------------------------------------------- one upload
    function uploadOne(item, action, onLoaded, offset = 0) {
        return new Promise((resolve) => {
            const f = item.file;
            const xhr = new XMLHttpRequest();
            currentXhr = xhr;
            xhr.open('POST', '/api/upload');
            xhr.responseType = 'json';
            xhr.setRequestHeader('Content-Type', 'application/octet-stream');
            xhr.setRequestHeader('X-File-Name', encodeURIComponent(f.name));
            xhr.setRequestHeader('X-File-Id', encodeURIComponent(fileId(f)));
            xhr.setRequestHeader('X-Total-Size', String(f.size));
            xhr.setRequestHeader('X-Upload-Offset', String(offset));
            xhr.setRequestHeader('X-On-Conflict', action);

            const startPct = f.size ? (offset / f.size) * 100 : 0;
            item.bar.hidden = false;
            item.fill.style.width = startPct.toFixed(1) + '%';
            setItemState(item, 'uploading', offset
                ? `ادامه از ${ltr(startPct.toFixed(1) + '%')}...`
                : ltr('0.0%'));

            let lastT = performance.now();
            let lastLoaded = 0;
            let speed = 0;

            xhr.upload.onprogress = (e) => {
                if (!e.lengthComputable) return;
                const sent = Math.min(e.loaded, f.size - offset);
                const loaded = offset + sent;               // کل بایت‌های رسیده از فایل
                const pct = f.size ? (loaded / f.size) * 100 : 100;
                const now = performance.now();
                if (now - lastT >= 500) {
                    const inst = (sent - lastLoaded) / ((now - lastT) / 1000);
                    speed = speed ? speed * 0.6 + inst * 0.4 : inst;
                    lastT = now;
                    lastLoaded = sent;
                }
                item.fill.style.width = pct.toFixed(1) + '%';
                item.stateEl.textContent = loaded >= f.size
                    ? 'ارسال شد، در حال ذخیره روی سیستم...'
                    : `${ltr(pct.toFixed(1) + '%')} — ${fmt(loaded)} از ${fmt(f.size)}` + (speed ? ` — ${ltr(fmt(speed) + '/s')}` : '');
                onLoaded(sent);
            };

            xhr.onload = () => {
                currentXhr = null;
                const r = xhr.response || {};
                if (xhr.status === 200 && r.ok) {
                    item.fill.style.width = '100%';
                    const renamed = r.name && r.name !== f.name ? ` (با نام ${r.name})` : '';
                    setItemState(item, 'done', 'آپلود شد' + renamed);
                    resolve({ ok: true });
                } else if (xhr.status === 409 && typeof r.have === 'number' && r.have !== offset) {
                    // سرور بخش دیگری از فایل را دارد: از همان نقطه ادامه می‌دهیم
                    resolve({ resync: true, have: r.have });
                } else {
                    const msg = r.error || `خطای سرور (${xhr.status})`;
                    setItemState(item, 'failed', msg + ' — دوباره «آپلود» را بزنید تا ادامه یابد.');
                    resolve({ ok: false, fatal: xhr.status === 507, message: msg });
                }
            };
            xhr.onerror = () => {
                currentXhr = null;
                const msg = 'ارتباط با سرور قطع شد.';
                setItemState(item, 'failed', msg + ' — دوباره «آپلود» را بزنید تا از همین‌جا ادامه یابد.');
                resolve({ ok: false, fatal: true, message: msg });
            };
            xhr.onabort = () => {
                currentXhr = null;
                setItemState(item, 'failed', 'لغو شد — با «آپلود» دوباره، ادامه می‌یابد.');
                resolve({ ok: false, fatal: true, aborted: true });
            };
            xhr.send(offset ? f.slice(offset) : f);
        });
    }

    // -------------------------------------------------------------- the batch
    async function runBatch(items) {
        setStatus('در حال بررسی فایل‌ها...');
        let check;
        try {
            const r = await fetch('/api/check', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ files: items.map((i) => ({ name: i.file.name, size: i.file.size, id: fileId(i.file) })) }),
            });
            check = await r.json();
            if (r.status === 409 && check.error) { setStatus(check.error, 'error'); return; }
            if (!r.ok) throw new Error('bad response');
        } catch (e) {
            setStatus('ارتباط با سرور برقرار نشد.', 'error');
            return;
        }
        const L = check.limits;

        // 1) limits: tell the user first, upload nothing
        if (check.too_big.length) {
            const list = check.too_big.map((i) => `${items[i].file.name} (${fmt(items[i].file.size)})`).join('، ');
            setStatus(`این فایل‌ها از حداکثر حجم مجاز هر فایل (${fmt(L.file)}) بزرگ‌ترند: ${list}. آن‌ها را از فهرست حذف کنید و دوباره آپلود را بزنید.`, 'error');
            return;
        }
        if (check.total > L.batch) {
            setStatus(`مجموع حجم فایل‌های انتخاب‌شده ${fmt(check.total)} است و از حداکثر مجاز ${fmt(L.batch)} بیشتر است. چند فایل را حذف کنید یا در چند نوبت آپلود کنید.`, 'error');
            return;
        }

        // 2) duplicates: replace / rename / skip
        const plan = items.map((item, i) => ({ item, action: 'rename', offset: Math.min((check.offsets || [])[i] || 0, item.file.size) }));
        let remembered = null;
        for (let k = 0; k < check.conflicts.length; k++) {
            const idx = check.conflicts[k];
            let choice = remembered;
            if (!choice) {
                setStatus('منتظر انتخاب شما برای فایل تکراری...');
                const res = await askConflict(check.names[idx], check.conflicts.length - k - 1);
                if (res.action === 'cancel') {
                    setStatus('آپلود لغو شد.', 'warn');
                    return;
                }
                choice = res.action;
                if (res.all) remembered = choice;
            }
            plan[idx].action = choice;
        }
        let skipped = 0;
        const todo = [];
        for (const p of plan) {
            if (p.action === 'skip') {
                setItemState(p.item, 'skipped', 'رد شد (فایل تکراری).');
                skipped++;
            } else {
                todo.push(p);
            }
        }
        if (!todo.length) {
            setStatus('همه‌ی فایل‌ها رد شدند و چیزی آپلود نشد.', 'warn');
            return;
        }

        // 3) free disk space, checked after we know what will really be uploaded
        const need = todo.reduce((s, p) => s + (p.item.file.size - p.offset), 0);
        if (need + L.margin > check.free) {
            setStatus(`فضای خالی دیسک کافی نیست. فضای لازم: ${fmt(need)} (به‌علاوه ${fmt(L.margin)} حاشیه‌ی اطمینان)، فضای خالی: ${fmt(check.free)}. چیزی آپلود نشد.`, 'error');
            return;
        }

        // 4) upload one by one with real progress
        overallEl.hidden = false;
        let doneBytes = 0;
        let ok = 0;
        let failed = 0;
        let fatalMessage = '';
        const paint = (loaded, finished) => {
            const pct = need ? Math.min(100, ((doneBytes + loaded) / need) * 100) : 100;
            overallFill.style.width = pct.toFixed(1) + '%';
            overallText.textContent = `کل: ${ltr(pct.toFixed(1) + '%')} — ${finished} از ${todo.length} فایل`;
        };
        paint(0, 0);
        setStatus('در حال آپلود...');

        for (const p of todo) {
            if (cancelled) break;
            let off = p.offset;
            let res = await uploadOne(p.item, p.action, (loaded) => paint(loaded, ok + failed), off);
            if (res.resync && !cancelled) {  // یک‌بار هم‌ترازی با نقطه‌ی واقعی سرور
                off = res.have;
                res = await uploadOne(p.item, p.action, (loaded) => paint(loaded, ok + failed), off);
            }
            doneBytes += p.item.file.size - p.offset;
            if (res.resync) { res = { ok: false, message: 'ادامه‌ی آپلود ممکن نشد.' }; setItemState(p.item, 'failed', res.message); }
            if (res.ok) {
                ok++;
            } else if (res.aborted) {
                break;                       // user pressed cancel: not a failure
            } else {
                failed++;
                if (res.fatal) {
                    fatalMessage = res.message;
                    break;
                }
            }
            paint(0, ok + failed);
        }

        const parts = [];
        if (ok) parts.push(`${ok} فایل آپلود شد`);
        if (failed) parts.push(`${failed} فایل ناموفق بود`);
        if (skipped) parts.push(`${skipped} فایل رد شد`);
        let text = parts.length ? parts.join('، ') + '.' : '';
        if (cancelled) text = (text + ' آپلود لغو شد.').trim();
        else if (fatalMessage) text = (text + ' ' + fatalMessage).trim();
        setStatus(text, failed || cancelled || fatalMessage ? 'warn' : 'ok');
    }

    uploadBtn.addEventListener('click', async () => {
        if (running) return;
        const items = queue.filter((q) => q.state === 'pending' || q.state === 'failed');
        if (!items.length) {
            setStatus('لطفاً فایل انتخاب کنید.', 'warn');
            return;
        }
        running = true;
        cancelled = false;
        setUiBusy(true);
        try {
            await runBatch(items);
        } catch (e) {
            setStatus('خطای غیرمنتظره: ' + e.message, 'error');
        }
        running = false;
        setUiBusy(false);
        loadFiles();
    });

    cancelBtn.addEventListener('click', () => {
        cancelled = true;
        if (currentXhr) currentXhr.abort();
    });

    window.addEventListener('beforeunload', (e) => {
        if (running) { e.preventDefault(); e.returnValue = ''; }
    });

    // --------------------------------------------------- files already on the PC
    const TYPES = [
        ['🖼 عکس', 'jpg jpeg png gif webp bmp heic heif svg tif tiff ico raw'],
        ['🎬 فیلم', 'mp4 mkv avi mov wmv flv webm m4v 3gp ts mpg mpeg'],
        ['🎵 صدا', 'mp3 wav flac aac ogg m4a wma opus amr'],
        ['📄 سند', 'pdf doc docx xls xlsx ppt pptx odt ods odp csv rtf epub'],
        ['📝 متن', 'txt md log json xml html htm css js py ini'],
        ['🗜 فشرده', 'zip rar 7z tar gz bz2 xz iso'],
        ['⚙ برنامه', 'exe msi apk apks xapk bat sh dmg deb'],
    ];
    const EXT_TYPE = new Map();
    TYPES.forEach(([label, exts]) => exts.split(' ').forEach((e) => EXT_TYPE.set(e, label)));

    function fileType(name) {
        const i = name.lastIndexOf('.');
        const ext = i > 0 ? name.slice(i + 1).toLowerCase() : '';
        return EXT_TYPE.get(ext) || '📁 فایل';
    }

    const selected = new Set();   // names of ticked files
    let shown = [];               // files currently listed
    const selAll = $('selAll');
    const selBar = $('selBar');

    function updateSelection() {
        for (const n of Array.from(selected)) if (!shown.some((f) => f.name === n)) selected.delete(n);
        const n = selected.size;
        selAll.checked = n > 0 && n === shown.length;
        selAll.indeterminate = n > 0 && n < shown.length;
        selBar.hidden = n === 0;
        document.body.style.paddingBottom = n ? '84px' : '';
        if (n) {
            const bytes = shown.filter((f) => selected.has(f.name)).reduce((a, f) => a + f.size, 0);
            $('selInfo').textContent = `${n} فایل انتخاب شد (${fmt(bytes)})`;
            $('selDownload').textContent = n === 1 ? 'دانلود' : 'دانلود (zip)';
        }
        listEl.querySelectorAll('.frow').forEach((row) => {
            const on = selected.has(row.dataset.name);
            row.classList.toggle('sel', on);
            row.querySelector('input').checked = on;
        });
    }

    function downloadSelected() {
        const names = shown.filter((f) => selected.has(f.name)).map((f) => f.name);
        if (!names.length) return;
        if (names.length === 1) {   // one file: a direct download, no zip needed
            const a = document.createElement('a');
            a.href = '/files/' + encodeURIComponent(names[0]) + '?dl=1';
            a.download = names[0];
            document.body.appendChild(a);
            a.click();
            a.remove();
            return;
        }
        const form = $('zipForm');
        form.replaceChildren();
        for (const n of names) {
            const inp = document.createElement('input');
            inp.type = 'hidden';
            inp.name = 'f';
            inp.value = n;
            form.appendChild(inp);
        }
        form.submit();
    }

    selAll.addEventListener('change', () => {
        selected.clear();
        if (selAll.checked) shown.forEach((f) => selected.add(f.name));
        updateSelection();
    });
    $('selClear').addEventListener('click', () => { selected.clear(); updateSelection(); });
    $('selDownload').addEventListener('click', downloadSelected);

    async function loadFiles() {
        try {
            const r = await fetch('/api/files', { cache: 'no-store' });
            const d = await r.json();
            listEl.replaceChildren();
            if (d.error) { diskEl.textContent = d.error; shown = []; updateSelection(); return; }
            shown = d.files;
            if (!d.files.length) {
                const div = document.createElement('div');
                div.className = 'fempty';
                div.textContent = 'هنوز فایلی آپلود نشده است.';
                listEl.appendChild(div);
            }
            d.files.forEach((f, i) => {
                const row = document.createElement('div');
                row.className = 'frow';
                row.style.setProperty('--n', Math.min(i, 12));
                row.dataset.name = f.name;
                row.setAttribute('role', 'row');

                const chk = document.createElement('label');
                chk.className = 'fchk';
                const cb = document.createElement('input');
                cb.type = 'checkbox';
                cb.setAttribute('aria-label', 'انتخاب ' + f.name);
                cb.addEventListener('change', () => {
                    if (cb.checked) selected.add(f.name); else selected.delete(f.name);
                    updateSelection();
                });
                chk.appendChild(cb);

                // نام: یک خط و کوتاه‌شده؛ با لمس کردن، نام کامل نشان داده می‌شود
                const name = document.createElement('span');
                name.className = 'fname';
                name.title = f.name;
                const bdi = document.createElement('bdi');
                bdi.textContent = f.name;
                name.appendChild(bdi);
                name.addEventListener('click', () => name.classList.toggle('open'));

                const type = document.createElement('span');
                type.className = 'ftype';
                type.textContent = fileType(f.name);

                const size = document.createElement('span');
                size.className = 'fsize';
                size.title = fmtDate(f.mtime);
                size.textContent = fmt(f.size);

                const dl = document.createElement('a');
                dl.className = 'fdl';
                dl.href = '/files/' + encodeURIComponent(f.name) + '?dl=1';
                dl.download = f.name;
                dl.title = 'دانلود';
                dl.setAttribute('aria-label', 'دانلود ' + f.name);
                dl.textContent = '⬇';

                row.append(chk, name, type, size, dl);
                listEl.appendChild(row);
            });
            diskEl.textContent = 'فضای خالی دیسک: ' + fmt(d.free);
            updateSelection();
        } catch (e) {
            diskEl.textContent = 'دریافت فهرست فایل‌ها ممکن نشد.';
        }
    }

    $('refreshButton').addEventListener('click', loadFiles);
    loadFiles();
})();
