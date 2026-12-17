(() => {
    document
        .querySelectorAll('input[maxlength="140"], textarea[maxlength="140"]')
        .forEach((field) => {
            if (field.closest('#register-form') || field.closest('.filter-bar')) {
                return;
            }

            let note = field.nextElementSibling;
            if (!note || !note.classList.contains('character-limit-note')) {
                note = document.createElement('small');
                note.className = 'character-limit-note';
                note.style.cssText =
                    'display:block;text-align:right;color:#94a3b8;font-size:12px;margin-top:4px;';
                field.insertAdjacentElement('afterend', note);
            }

            const minLength = Number(field.getAttribute('minlength')) || 0;
            const suffix = minLength ? ` (en az ${minLength} karakter)` : '';
            const update = () => {
                const remaining = Math.max(0, field.maxLength - field.value.length);
                note.textContent = `${remaining} karakter kaldı${suffix}`;
            };

            field.addEventListener('input', update);
            update();
        });
})();
