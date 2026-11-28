// Clearyx Shared UI Utilities: Non-blocking Toast Notifications, Confirmation Modals & Client-Side QR Helper
(function () {
    // 1. Toast Container
    function ensureToastContainer() {
        let container = document.getElementById('clearyx-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'clearyx-toast-container';
            container.className = 'fixed bottom-5 right-5 z-[100] flex flex-col gap-2.5 max-w-sm w-full pointer-events-none px-4 sm:px-0';
            document.body.appendChild(container);
        }
        return container;
    }

    window.showToast = function (message, type = 'success', duration = 4200) {
        if (!document.body) return;
        const container = ensureToastContainer();
        const toast = document.createElement('div');
        const palette = {
            success: 'bg-slate-900/95 border-emerald-500/50 text-emerald-300 shadow-emerald-950/50',
            error: 'bg-slate-900/95 border-rose-500/50 text-rose-300 shadow-rose-950/50',
            warning: 'bg-slate-900/95 border-amber-500/50 text-amber-300 shadow-amber-950/50',
            info: 'bg-slate-900/95 border-indigo-500/50 text-indigo-300 shadow-indigo-950/50'
        };
        const badge = {
            success: '✓',
            error: '✕',
            warning: '!',
            info: 'i'
        };
        toast.className = `pointer-events-auto flex items-start gap-3 px-4 py-3 rounded-2xl border shadow-2xl backdrop-blur-md text-xs font-mono transition-all duration-300 ${palette[type] || palette.info}`;

        const iconSpan = document.createElement('span');
        iconSpan.className = 'w-5 h-5 rounded-lg bg-white/10 flex items-center justify-center font-bold shrink-0 mt-0.5';
        iconSpan.textContent = badge[type] || '✓';

        const textDiv = document.createElement('div');
        textDiv.className = 'flex-1 leading-relaxed text-slate-100 font-sans';
        textDiv.textContent = String(message || '');

        const closeBtn = document.createElement('button');
        closeBtn.className = 'text-slate-400 hover:text-white ml-2 font-bold';
        closeBtn.textContent = '×';
        closeBtn.onclick = () => toast.remove();

        toast.appendChild(iconSpan);
        toast.appendChild(textDiv);
        toast.appendChild(closeBtn);
        container.appendChild(toast);

        if (duration > 0) {
            setTimeout(() => {
                toast.style.opacity = '0';
                toast.style.transform = 'translateY(8px)';
                setTimeout(() => toast.remove(), 250);
            }, duration);
        }
    };

    // Persist toast across page reload
    window.toastAndReload = function (message, type = 'success') {
        try {
            sessionStorage.setItem('clearyx_flash_toast', JSON.stringify({ message, type }));
        } catch (e) {}
        location.reload();
    };

    document.addEventListener('DOMContentLoaded', () => {
        try {
            const raw = sessionStorage.getItem('clearyx_flash_toast');
            if (raw) {
                sessionStorage.removeItem('clearyx_flash_toast');
                const parsed = JSON.parse(raw);
                if (parsed && parsed.message) {
                    window.showToast(parsed.message, parsed.type || 'success');
                }
            }
        } catch (e) {}
    });
})();
