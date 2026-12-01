import { alpha, createTheme } from '@mui/material/styles';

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
    MuiSelect: {
      styleOverrides: {
        select: { minWidth: 0 },
        icon: ({ theme }) => ({ color: theme.palette.text.secondary }),
      },
    },
    MuiMenu: {
      styleOverrides: {
        paper: ({ theme }) => ({
          maxWidth: 'min(38rem, calc(100vw - 32px))',
          backgroundImage: 'none',
          border: `1px solid ${theme.palette.divider}`,
        }),
        list: { padding: 4 },
      },
    },
    MuiMenuItem: {
      styleOverrides: {
        root: ({ theme }) => ({
          minHeight: 40,
          padding: '8px 12px',
          borderRadius: 4,
          fontSize: '0.9375rem',
          whiteSpace: 'normal',
          overflowWrap: 'anywhere',
          display: 'block',
          '&.Mui-selected': { color: theme.palette.primary.main, fontWeight: 600 },
          '&.Mui-focusVisible': {
            backgroundColor: alpha(theme.palette.primary.main, 0.16),
            outline: `1px solid ${theme.palette.primary.main}`,
            outlineOffset: -1,
          },
        }),
      },
    },
  },
});
