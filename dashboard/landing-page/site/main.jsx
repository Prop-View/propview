// Standalone entry for the public marketing site (Vercel). Ships only the
// landing page: no dashboard, no auth screens, no dev design sheet.
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import Landing from '../src/Landing'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <BrowserRouter>
      <Landing />
    </BrowserRouter>
  </StrictMode>,
)
