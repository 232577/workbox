"""Use the original site's own login and logout controls from the isolated world."""


SAVED_LOGIN = r'''async ({origin, username, password, deadline, requestKey}, state) => {
    const observe = globalThis.workboxSiteObservation;
    if (location.origin !== origin || self !== top || !observe) return 'unavailable';

    const abort = new AbortController();
    const pending = globalThis.workboxSitePending ??= new Map();
    pending.set(requestKey, abort);
    let interaction = observe().interaction;
    const current = () => location.origin === origin && !globalThis.workboxSiteClosed &&
        !abort.signal.aborted && Date.now() < deadline && observe().interaction === interaction;
    const active = node => node && node.getClientRects().length &&
        getComputedStyle(node).visibility === 'visible' && !node.matches(':disabled,[aria-disabled="true"]');
    const one = (root, selector) => {
        const nodes = root.querySelectorAll(selector);
        return nodes.length === 1 && active(nodes[0]) ? nodes[0] : null;
    };
    const key = value => typeof value === 'string' ? value.normalize('NFC').trim().toLowerCase() : '';
    const signedOut = () => observe().label === '未登录';
    const known = user => user && key(user.account) && typeof user.name === 'string' && user.name.trim() &&
        ['材料', '代码'].includes(user.role);
    const consistent = user => known(user) && observe().label === user.name.trim() + ' · ' + user.role;
    const auth = async () => {
        const response = await fetch('/api/me', {
            credentials: 'same-origin', mode: 'same-origin', redirect: 'error', cache: 'no-store',
            signal: AbortSignal.any([abort.signal, AbortSignal.timeout(3000)])
        });
        if (response.status === 401) return null;
        if (!response.ok) throw new Error('read');
        const user = (await response.json())?.user;
        if (user === null) return null;
        if (!known(user)) throw new Error('identity');
        return user;
    };
    const wait = async probe => {
        const end = Math.min(deadline, Date.now() + 6500);
        do {
            if (!current()) return undefined;
            const result = await probe();
            if (current() && result !== undefined) return result;
            await new Promise(resolve => setTimeout(resolve, 200));
        } while (Date.now() < end);
        return undefined;
    };
    const loginForm = () => {
        const form = one(document, '#loginForm');
        if (!(form instanceof HTMLFormElement)) return undefined;
        const account = one(form, 'input#account');
        const secret = one(form, 'input#password[type="password"]');
        const submit = one(form, 'button[type="submit"]');
        if (!(account && secret && submit) || account.form !== form || secret.form !== form ||
            submit.form !== form) return undefined;
        return {form, account, secret, submit};
    };
    let entered = null;
    try {
        const existing = await wait(async () => {
            const user = await auth();
            if (user && (user.mustChange || consistent(user))) return user;
            if (user === null && signedOut()) return null;
            return undefined;
        });
        if (existing === undefined || existing?.mustChange) return 'manual-required';
        if (existing && key(existing.account) === key(username)) return 'ready';
        if (existing) {
            const logout = one(document, '#logout');
            if (!logout || !current() || !consistent(existing)) return 'manual-required';
            state.started = true;
            logout.click();
            const loggedOut = await wait(async () => {
                const user = await auth();
                if (user === null && signedOut()) return true;
                if (user && key(user.account) !== key(existing.account)) return false;
                return undefined;
            });
            if (loggedOut !== true) return 'manual-required';
        }

        const fields = await wait(() => signedOut() ? loginForm() : undefined);
        if (!fields || !current() || !signedOut()) return 'manual-required';
        const accountBefore = key(fields.account.value);
        // A confirmed switch can replace form values the site retained from the old account.
        if (!existing && (fields.secret.value || (accountBefore && accountBefore !== key(username))))
            return 'manual-required';

        const {form, account, secret, submit} = fields;
        account.value = username;
        secret.value = password;
        entered = secret;
        // Native listeners still receive submit; never fall through to an HTML form navigation.
        const preventNavigation = event => event.preventDefault();
        form.addEventListener('submit', preventNavigation, true);
        try {
            state.started = true;
            submit.click();
        } finally {
            // Chromium may mark the synchronous native submit event as trusted.
            interaction = observe().interaction;
            form.removeEventListener('submit', preventNavigation, true);
        }
        const result = await wait(async () => {
            const user = await auth();
            if (user && (user.mustChange || key(user.account) !== key(username))) return 'manual-required';
            if (consistent(user)) return 'ready';
            return undefined;
        });
        return result || 'manual-required';
    } catch (_) {
        return current() ? 'unavailable' : 'manual-required';
    } finally {
        if (entered?.value === password) entered.value = '';
        pending.delete(requestKey);
    }
}'''
