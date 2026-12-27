import { createRoot } from 'react-dom/client'
import '@fontsource-variable/space-grotesk'
import '@fontsource/ibm-plex-mono/latin-400.css'
import '@fontsource/ibm-plex-mono/latin-500.css'
import './base.css'
import './desk.css'
import './panel.css'
import './pages.css'
import './responsive.css'
import './pair.css'
import './focus.css'
import App from './App'

createRoot(document.getElementById('root')!).render(<App />)
