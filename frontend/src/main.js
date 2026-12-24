import './app.css'

// Self-hosted fonts (offline after `npm install`; replaces the mockup's
// Google Fonts CDN @import — required under Tauri CSP later).
import '@fontsource/archivo-black/400.css'
import '@fontsource/inter/400.css'
import '@fontsource/inter/500.css'
import '@fontsource/inter/600.css'
import '@fontsource/inter/700.css'
import '@fontsource/jetbrains-mono/400.css'
import '@fontsource/jetbrains-mono/500.css'
import '@fontsource/jetbrains-mono/700.css'
import '@fontsource/noto-sans-tc/400.css'
import '@fontsource/noto-sans-tc/500.css'
import '@fontsource/noto-sans-tc/700.css'

import { mount } from 'svelte'
import App from './App.svelte'
import { ready } from './lib/i18n.js'

// Svelte 5 removed the class-based client component API: `new App({ target })`
// throws rather than mounting. `mount()` is the replacement and returns the
// component instance for `unmount()`, which nothing here needs — the SPA owns
// the page for its whole lifetime.
ready.then(() => mount(App, { target: document.getElementById('app') }))
