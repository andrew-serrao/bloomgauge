// The menu bar panel's page (1.62): the small window under the flower. The window's own entry
// is local-entry.tsx; this one carries only the panel and the theme tokens, no Tailwind and no
// app shell, so it opens at once.
import React from 'react';
import { createRoot } from 'react-dom/client';
import { MenubarPanel } from './components/dashboard/menubar-panel';
import './app/theme-palette.css';
createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <MenubarPanel />
  </React.StrictMode>,
);
