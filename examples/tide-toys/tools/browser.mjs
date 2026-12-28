/** A web server for a finished build, and a Chrome in the background that is steered through its debugging port. Needs no packages. */
import { spawn } from 'node:child_process';
import { createReadStream, existsSync, mkdtempSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import { tmpdir } from 'node:os';
import { extname, join, normalize } from 'node:path';

const TYPES = { '.html': 'text/html', '.js': 'text/javascript', '.json': 'application/json', '.css': 'text/css', '.png': 'image/png', '.jpg': 'image/jpeg', '.ttf': 'font/ttf', '.wasm': 'application/wasm', '.ogg': 'audio/ogg', '.mp3': 'audio/mpeg' };
const CHROME = [process.env.CHROME, '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome', '/usr/bin/google-chrome', 'C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe'];

export const pause = seconds => new Promise(done => setTimeout(done, seconds * 1000));

export function serve(folder) {
    const server = createServer((request, response) => {
        const file = join(folder, normalize(decodeURIComponent(new URL(request.url, 'http://x').pathname)).replace(/^([/\\])$/, '/index.html'));
        if (request.url === '/favicon.ico') { response.writeHead(204).end(); return; }
        if (!file.startsWith(folder) || !existsSync(file) || !statSync(file).isFile()) { response.writeHead(404).end(); return; }
        response.writeHead(200, { 'content-type': TYPES[extname(file)] ?? 'application/octet-stream', 'cache-control': 'no-store' });
        createReadStream(file).pipe(response);
    });
    return new Promise(done => server.listen(0, '127.0.0.1', () => done({ url: `http://127.0.0.1:${server.address().port}/`, close: () => { server.close(); server.closeAllConnections(); } })));
}

/**
 * Counts the time in which the page really drew frames. On a machine that is busy with other work a page can stand still for seconds;
 * waiting is measured with this clock, so that a slow machine is not taken for a mistake of the game. Every standstill is remembered.
 */
const FRAMES = `(() => {
    const frames = globalThis.drawnFrames = { time: 0, stalls: [] };
    let last = performance.now();
    requestAnimationFrame(function next(now) {
        const gap = now - last;
        last = now;
        frames.time += Math.max(0, Math.min(gap, 100));
        if (gap > 400) frames.stalls.push(Math.round(gap));
        requestAnimationFrame(next);
    });
})()`;

export class Browser {
    /** The profile folder keeps the save of the game, so a second browser with the same folder is a restart of the device. */
    static async start({ profile, width = 375, height = 667, scale = 2, language = 'zh-CN' } = {}) {
        const program = CHROME.find(one => one && existsSync(one));
        if (!program) throw new Error('Google Chrome was not found. Set CHROME to its program file.');
        const browser = new Browser();
        browser.temporary = profile ? null : mkdtempSync(join(tmpdir(), 'tide-toys-'));
        browser.size = { width, height, scale };
        browser.child = spawn(program, ['--headless=new', '--remote-debugging-port=0', `--user-data-dir=${profile ?? browser.temporary}`, '--no-first-run', '--no-default-browser-check', '--mute-audio', '--hide-scrollbars',
            '--disable-background-timer-throttling', '--disable-renderer-backgrounding', '--autoplay-policy=no-user-gesture-required', `--lang=${language}`, '--window-size=800,1400', 'about:blank'], { stdio: ['ignore', 'ignore', 'pipe'], env: { ...process.env, LANGUAGE: language } });
        const address = await new Promise((done, fail) => {
            let text = '';
            browser.child.stderr.on('data', data => { text += data; const found = text.match(/DevTools listening on (ws:\S+)/); if (found) done(found[1]); });
            browser.child.on('exit', code => fail(new Error(`Chrome ended with ${code}: ${text.slice(-300)}`)));
        });
        const pages = await (await fetch(`http://127.0.0.1:${new URL(address).port}/json`)).json();
        browser.socket = new WebSocket(pages.find(page => page.type === 'page').webSocketDebuggerUrl);
        browser.waiting = new Map();
        browser.problems = [];
        browser.count = 0;
        browser.socket.onmessage = event => browser.receive(JSON.parse(event.data));
        await new Promise((done, fail) => { browser.socket.onopen = done; browser.socket.onerror = fail; });
        await Promise.all([browser.send('Runtime.enable'), browser.send('Log.enable'), browser.send('Page.enable')]);
        await browser.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: scale, mobile: true });
        await browser.send('Emulation.setTouchEmulationEnabled', { enabled: true });
        await browser.send('Emulation.setLocaleOverride', { locale: language });
        await browser.send('Page.addScriptToEvaluateOnNewDocument', { source: FRAMES });
        await browser.send('Page.addScriptToEvaluateOnNewDocument', { source: `Object.defineProperty(navigator, 'language', { get: () => '${language}' });` });
        return browser;
    }

    receive(message) {
        if (message.id) { const { done, fail } = this.waiting.get(message.id); this.waiting.delete(message.id); message.error ? fail(new Error(message.error.message)) : done(message.result); return; }
        if (message.method === 'Runtime.exceptionThrown') this.problems.push(message.params.exceptionDetails.exception?.description ?? message.params.exceptionDetails.text);
        if (message.method === 'Runtime.consoleAPICalled' && message.params.type === 'error') this.problems.push(message.params.args.map(one => one.value ?? one.description).join(' '));
        if (message.method === 'Log.entryAdded' && message.params.entry.level === 'error') this.problems.push(message.params.entry.text + ' ' + (message.params.entry.url ?? ''));
    }

    send(method, params = {}) {
        const id = ++this.count;
        return new Promise((done, fail) => { this.waiting.set(id, { done, fail }); this.socket.send(JSON.stringify({ id, method, params })); });
    }

    async run(code) {
        const answer = await this.send('Runtime.evaluate', { expression: code, awaitPromise: true, returnByValue: true });
        if (answer.exceptionDetails) throw new Error(answer.exceptionDetails.exception?.description ?? answer.exceptionDetails.text);
        return answer.result.value;
    }

    open(url) { return this.send('Page.navigate', { url }); }

    /** Answers whether the page has drawn frames for this many seconds, or has not moved for a minute more. */
    patience(seconds) {
        const end = Date.now() + (seconds + 60) * 1000;
        let begun = null;
        return async () => {
            const time = await this.run('globalThis.drawnFrames ? drawnFrames.time : 0').catch(() => 0);
            // A new page begins at nothing again.
            if (begun === null || time < begun) begun = time;
            return time - begun > seconds * 1000 || Date.now() > end;
        };
    }

    /** Milliseconds of every standstill of more than 0.4 seconds since the page was opened. */
    stalls() { return this.run('globalThis.drawnFrames ? drawnFrames.stalls : []').catch(() => []); }

    /** Wait until the code gives something true. */
    async until(code, seconds = 20, what = code) {
        for (const over = this.patience(seconds); ;) {
            const value = await this.run(code).catch(() => null);
            if (value) return value;
            if (this.problems.length) throw new Error(`the game reported a problem while waiting for ${what}\n${this.problems.slice(-3).join('\n')}`);
            if (await over()) throw new Error(`waited ${seconds} seconds for ${what}\n${this.problems.slice(-5).join('\n')}`);
            await pause(0.05);
        }
    }

    touch(type, point) { return this.send('Input.dispatchTouchEvent', { type, touchPoints: point ? [{ x: point.x, y: point.y }] : [] }); }

    async tap(point) { await this.touch('touchStart', point); await pause(0.03); await this.touch('touchEnd'); }

    async drag(from, to, steps = 5, seconds = 0.08) {
        await this.touch('touchStart', from);
        for (let step = 1; step <= steps; step++) { await pause(seconds / steps); await this.touch('touchMove', { x: from.x + (to.x - from.x) * step / steps, y: from.y + (to.y - from.y) * step / steps }); }
        await pause(0.02);
        await this.touch('touchEnd');
    }

    async shot(file) { writeFileSync(file, Buffer.from((await this.send('Page.captureScreenshot', { format: 'png' })).data, 'base64')); return file; }

    async close() {
        const gone = new Promise(done => this.child.on('exit', done));
        // Close it properly: Chrome writes the save to disk when it ends.
        this.send('Browser.close').catch(() => {});
        const late = setTimeout(() => this.child.kill('SIGKILL'), 5000);
        await gone;
        clearTimeout(late);
        this.socket.close();
        this.child.stderr.destroy();
        if (this.temporary) rmSync(this.temporary, { recursive: true, force: true, maxRetries: 5 });
    }
}
