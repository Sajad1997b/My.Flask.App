(() => {
    'use strict';
    const reduce = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;

    // لایه‌ی پس‌زمینه‌ی زنده
    const layer = document.createElement('div');
    layer.className = 'bg-fx';
    layer.setAttribute('aria-hidden', 'true');
    for (let i = 1; i <= 5; i++) {
        const b = document.createElement('div');
        b.className = 'blob b' + i;
        layer.appendChild(b);
    }

    if (!reduce) {
        // حباب‌های نورانی که آرام بالا می‌روند (روی گوشی کمتر، برای سبکی)
        const count = innerWidth < 600 ? 9 : 16;
        for (let i = 0; i < count; i++) {
            const b = document.createElement('span');
            const size = 10 + Math.random() * 46;
            b.className = 'bub';
            b.style.cssText =
                `width:${size.toFixed(0)}px;height:${size.toFixed(0)}px;left:${(Math.random() * 100).toFixed(1)}%;` +
                `--d:${(16 + Math.random() * 20).toFixed(1)}s;--dl:${(-Math.random() * 30).toFixed(1)}s;` +
                `--sx:${(Math.random() * 90 - 45).toFixed(0)}px;--o:${(0.35 + Math.random() * 0.45).toFixed(2)}`;
            layer.appendChild(b);
        }

        // نوری نرم که انگشت یا ماوس را دنبال می‌کند
        const spot = document.createElement('div');
        spot.className = 'spot';
        layer.appendChild(spot);
        let tx = innerWidth / 2, ty = innerHeight / 2, x = tx, y = ty, raf = 0, idle = 0;
        const loop = () => {
            x += (tx - x) * 0.12;
            y += (ty - y) * 0.12;
            spot.style.transform = `translate3d(${x.toFixed(1)}px,${y.toFixed(1)}px,0)`;
            raf = Math.abs(tx - x) + Math.abs(ty - y) > 0.5 ? requestAnimationFrame(loop) : 0;
        };
        addEventListener('pointermove', (e) => {
            tx = e.clientX; ty = e.clientY;
            spot.classList.add('on');
            clearTimeout(idle);
            idle = setTimeout(() => spot.classList.remove('on'), 2500);
            if (!raf) raf = requestAnimationFrame(loop);
        }, { passive: true });
    }

    const mount = () => document.body.prepend(layer);
    if (document.body) mount(); else document.addEventListener('DOMContentLoaded', mount);

    // ریپل روی دکمه‌ها
    document.addEventListener('pointerdown', (e) => {
        const el = e.target.closest && e.target.closest('button, .pick, .fdl');
        if (!el || el.disabled || reduce) return;
        const r = el.getBoundingClientRect();
        const d = Math.max(r.width, r.height) * 2;
        const dot = document.createElement('span');
        dot.className = 'ripple';
        dot.style.cssText = `width:${d}px;height:${d}px;left:${e.clientX - r.left - d / 2}px;top:${e.clientY - r.top - d / 2}px`;
        el.appendChild(dot);
        setTimeout(() => dot.remove(), 700);
    }, { passive: true });
})();
