// Clearyx shared UI: toast notifications, toast-after-reload, scroll reveal.
(function () {
    function ensureToastContainer() {
        let container = document.getElementById('clearyx-toast-container');
        if (!container) {
            container = document.createElement('div');
            container.id = 'clearyx-toast-container';
            container.setAttribute('role', 'status');
            container.setAttribute('aria-live', 'polite');
            container.className = 'fixed bottom-5 right-5 left-5 sm:left-auto z-[100] flex flex-col gap-2 sm:w-[380px] pointer-events-none';
            document.body.appendChild(container);
        }
        return container;
    }

    const ACCENTS = {
        success: 'bg-accent-500',
        error: 'bg-brick-600',
        warning: 'bg-ochre-600',
        info: 'bg-ink-400'
    };
    const LABELS = { success: 'Successful', error: 'Not successful', warning: 'Please note', info: 'Notice' };

    window.showToast = function (message, type = 'success', duration = 4800) {
        if (!document.body) return;
        if (type === 'danger') type = 'error';
        const container = ensureToastContainer();
        const toast = document.createElement('div');
        toast.className = 'pointer-events-auto flex items-stretch overflow-hidden rounded-lg bg-ink text-paper-50 shadow-modal animate-rise';

        const bar = document.createElement('span');
        bar.className = 'w-1 shrink-0 ' + (ACCENTS[type] || ACCENTS.info);

        const body = document.createElement('div');
        body.className = 'flex-1 px-4 py-3.5';
        const title = document.createElement('p');
        title.className = 'text-[11px] font-semibold uppercase tracking-eyebrow text-paper-300/70';
        title.textContent = LABELS[type] || LABELS.info;
        const text = document.createElement('p');
        text.className = 'mt-0.5 text-[14px] leading-snug';
        text.textContent = String(message || '');
        body.append(title, text);

        const close = document.createElement('button');
        close.type = 'button';
        close.className = 'px-3 text-paper-300/60 hover:text-paper-50 text-lg leading-none';
        close.setAttribute('aria-label', 'Close');
        close.textContent = '×';
        close.onclick = () => toast.remove();

        toast.append(bar, body, close);
        container.appendChild(toast);

        if (duration > 0) {
            setTimeout(() => {
                toast.style.transition = 'opacity .25s, transform .25s';
                toast.style.opacity = '0';
                toast.style.transform = 'translateY(6px)';
                setTimeout(() => toast.remove(), 260);
            }, duration);
        }
    };

    // ---------------------------------------------------------------------------------------
    // In-page confirm / prompt dialogs (replace the browser's native grey boxes).
    //   await confirmDialog('Delete this due?')                          -> true | false
    //   await confirmDialog({ title, message, confirmLabel, tone })      -> true | false
    //   await promptDialog({ title, message, label, type: 'password' })  -> string | null
    // A plain string is split on its first blank line into title + message. The button label
    // and tone (danger for destructive verbs) are inferred unless given.
    // ---------------------------------------------------------------------------------------
    const VERB_LABELS = [
        [/^(permanently )?delete/i, 'Delete', 'danger'], [/^remove/i, 'Remove', 'danger'],
        [/^decline/i, 'Decline', 'danger'], [/^cancel/i, 'Yes, cancel it', 'danger'],
        [/^approve|^accept/i, 'Approve', 'accent'], [/^countersign/i, 'Countersign', 'accent'],
        [/^vote/i, 'Cast vote', 'accent'], [/^send/i, 'Send', 'primary'], [/^issue/i, 'Issue', 'primary'],
        [/^transfer/i, 'Transfer', 'primary'], [/^confirm/i, 'Confirm', 'primary'], [/^toggle/i, 'Continue', 'primary']
    ];

    function normalise(opts) {
        if (typeof opts === 'string') {
            const text = opts.trim();
            const split = text.indexOf('\n\n');
            opts = split > 0 ? { title: text.slice(0, split), message: text.slice(split + 2) } : { title: text };
        }
        const first = (opts.title || '').replace(/^["“]/, '');
        const match = VERB_LABELS.find(([re]) => re.test(first));
        return {
            title: opts.title || 'Do you want to continue?',
            message: opts.message || '',
            confirmLabel: opts.confirmLabel || (match ? match[1] : 'Yes, continue'),
            cancelLabel: opts.cancelLabel || 'Cancel',
            tone: opts.tone || (match ? match[2] : 'primary'),
            input: opts.input || null
        };
    }

    function openDialog(rawOpts) {
        const o = normalise(rawOpts);
        return new Promise((resolve) => {
            const previouslyFocused = document.activeElement;
            const overlay = document.createElement('div');
            overlay.className = 'modal';
            overlay.setAttribute('role', 'alertdialog');
            overlay.setAttribute('aria-modal', 'true');

            const panel = document.createElement('form');
            panel.className = 'modal-panel sm:max-w-md';
            panel.noValidate = true;

            const head = document.createElement('div');
            head.className = 'modal-head';
            const title = document.createElement('h3');
            title.className = 'modal-title';
            title.id = 'clx-dialog-title';
            title.textContent = o.title;
            overlay.setAttribute('aria-labelledby', title.id);
            head.appendChild(title);

            const body = document.createElement('div');
            body.className = 'modal-body';
            if (o.message) {
                const msg = document.createElement('p');
                msg.className = 'text-[15px] leading-relaxed text-ink-600 whitespace-pre-line';
                msg.textContent = o.message;
                body.appendChild(msg);
            }
            let input = null;
            if (o.input) {
                const field = document.createElement('div');
                field.className = 'field';
                const label = document.createElement('label');
                label.className = 'label';
                label.htmlFor = 'clx-dialog-input';
                label.textContent = o.input.label || 'Value';
                input = document.createElement('input');
                input.id = 'clx-dialog-input';
                input.className = 'input';
                input.type = o.input.type || 'text';
                input.autocomplete = o.input.type === 'password' ? 'current-password' : 'off';
                if (o.input.placeholder) input.placeholder = o.input.placeholder;
                field.append(label, input);
                body.appendChild(field);
            }

            const foot = document.createElement('div');
            foot.className = 'modal-foot';
            const cancel = document.createElement('button');
            cancel.type = 'button';
            cancel.className = 'btn-ghost';
            cancel.textContent = o.cancelLabel;
            const ok = document.createElement('button');
            ok.type = 'submit';
            ok.className = o.tone === 'danger' ? 'btn bg-brick-600 text-paper-50 hover:bg-brick-700 shadow-card'
                : o.tone === 'accent' ? 'btn-accent' : 'btn-primary';
            ok.textContent = o.confirmLabel;
            foot.append(cancel, ok);

            panel.append(head, body, foot);
            overlay.appendChild(panel);
            document.body.appendChild(overlay);

            function close(result) {
                document.removeEventListener('keydown', onKey, true);
                overlay.remove();
                if (previouslyFocused && previouslyFocused.focus) previouslyFocused.focus();
                resolve(result);
            }
            function onKey(e) {
                if (e.key === 'Escape') { e.stopPropagation(); close(o.input ? null : false); }
                if (e.key === 'Tab') {  // keep focus inside the dialog
                    const focusables = [...panel.querySelectorAll('input, button')];
                    const idx = focusables.indexOf(document.activeElement);
                    if (e.shiftKey && idx <= 0) { e.preventDefault(); focusables[focusables.length - 1].focus(); }
                    else if (!e.shiftKey && idx === focusables.length - 1) { e.preventDefault(); focusables[0].focus(); }
                }
            }
            cancel.onclick = () => close(o.input ? null : false);
            overlay.addEventListener('mousedown', (e) => { if (e.target === overlay) close(o.input ? null : false); });
            panel.onsubmit = (e) => {
                e.preventDefault();
                if (input && !input.value) { input.focus(); return; }
                close(input ? input.value : true);
            };
            document.addEventListener('keydown', onKey, true);
            (input || ok).focus();
        });
    }

    window.confirmDialog = (opts) => openDialog(opts);
    window.promptDialog = (opts) => openDialog({ ...opts, input: { label: opts.label, type: opts.type, placeholder: opts.placeholder } });

    // Show a toast after a full page reload (used after successful actions).
    window.toastAndReload = function (message, type = 'success') {
        try { sessionStorage.setItem('clearyx_flash_toast', JSON.stringify({ message, type })); } catch (e) { /* storage blocked */ }
        location.reload();
    };

    document.addEventListener('DOMContentLoaded', () => {
        try {
            const raw = sessionStorage.getItem('clearyx_flash_toast');
            if (raw) {
                sessionStorage.removeItem('clearyx_flash_toast');
                const parsed = JSON.parse(raw);
                if (parsed && parsed.message) window.showToast(parsed.message, parsed.type || 'success');
            }
        } catch (e) { /* ignore */ }

        // Scroll reveal for elements marked .reveal
        const items = document.querySelectorAll('.reveal');
        if (!items.length) return;
        if (!('IntersectionObserver' in window)) { items.forEach(el => el.classList.add('is-visible')); return; }
        const io = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) { entry.target.classList.add('is-visible'); io.unobserve(entry.target); }
            });
        }, { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
        items.forEach(el => io.observe(el));
    });
})();
