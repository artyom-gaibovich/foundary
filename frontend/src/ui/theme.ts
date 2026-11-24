import { createTheme } from '@mui/material/styles';

export const styleNonce = document.querySelector<HTMLMetaElement>('meta[name="foundary-style-nonce"]')?.nonce || undefined;

export const adminTheme = createTheme({
  palette: {
    mode: 'dark',
    primary: { main: '#8ec8ff' },
    error: { main: '#ff9992' },
    success: { main: '#9cd8ba' },
    warning: { main: '#f1c982' },
    background: { default: '#0f1419', paper: '#161c24' },
    text: { primary: '#e6edf3', secondary: '#a9b6c5' },
    divider: '#2b3543',
  },
  shape: { borderRadius: 7 },
  typography: {
    fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
    button: { textTransform: 'none', fontWeight: 600 },
  },
  components: {
    MuiButton: { styleOverrides: { root: { minHeight: 44 }, sizeSmall: { minHeight: 36 } } },
    MuiOutlinedInput: {
      styleOverrides: {
        root: { minHeight: 44 },
        notchedOutline: { borderColor: '#526078' },
      },
    },
  },
});
