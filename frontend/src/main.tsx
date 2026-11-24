import React from 'react';
import ReactDOM from 'react-dom/client';
import createCache from '@emotion/cache';
import { CacheProvider } from '@emotion/react';
import { ThemeProvider } from '@mui/material/styles';
import { App } from './App';
import './style.css';
import { adminTheme, styleNonce } from './ui/theme';
import './ui/ui.css';

const styleCache = createCache({ key: 'foundary', nonce: styleNonce });

ReactDOM.createRoot(document.getElementById('root')!).render(
  <React.StrictMode>
    <CacheProvider value={styleCache}><ThemeProvider theme={adminTheme}><App /></ThemeProvider></CacheProvider>
  </React.StrictMode>,
);
