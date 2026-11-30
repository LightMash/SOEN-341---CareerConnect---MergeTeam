import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App.tsx'
import { GoogleOAuthProvider } from '@react-oauth/google'
import { googleClientId } from './components/GoogleSignIn'
import { initTheme } from './theme'

initTheme() // follow the saved Light/Dark/System choice (and OS changes)

// The non-null assertion (!) tells TypeScript "trust me, this element
// exists" — getElementById's return type is `HTMLElement | null` since
// TypeScript can't know at compile time whether index.html actually has
// a <div id="root">. It does (Vite's template creates it), so this is safe.
createRoot(document.getElementById('root')!).render(
  <StrictMode>
    {/* Loads Google's sign-in script once for the whole app. Skipped when no
        client ID is configured, so the app still runs without Google set up. */}
    {googleClientId() ? (
      <GoogleOAuthProvider clientId={googleClientId()}>
        <App />
      </GoogleOAuthProvider>
    ) : (
      <App />
    )}
  </StrictMode>,
)
