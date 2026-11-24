import { useId, type ReactNode } from 'react';
import Alert from '@mui/material/Alert';
import Button, { type ButtonProps } from '@mui/material/Button';
import Chip from '@mui/material/Chip';
import Dialog from '@mui/material/Dialog';
import DialogActions from '@mui/material/DialogActions';
import DialogContent from '@mui/material/DialogContent';
import DialogTitle from '@mui/material/DialogTitle';
import Drawer from '@mui/material/Drawer';
import TextField, { type TextFieldProps } from '@mui/material/TextField';
import useMediaQuery from '@mui/material/useMediaQuery';

export const useCompact = () => useMediaQuery('(max-width:760px)');

export function ActionButton({ variant = 'outlined', ...props }: ButtonProps) {
  return <Button variant={variant} {...props} />;
}

export function FormField(props: TextFieldProps) {
  return <TextField size="small" {...props} />;
}

export function SelectField({ children, ...props }: Omit<TextFieldProps, 'select' | 'slotProps'>) {
  return <FormField {...props} select slotProps={{ select: { native: true }, inputLabel: { shrink: true } }}>
    {children}
  </FormField>;
}

export function FilterField({ label, value, onChange }: {
  label: string; value: string; onChange: (value: string) => void;
}) {
  return <FormField label={label} value={value} type="search" onChange={event => onChange(event.target.value)} />;
}

type Tone = 'default' | 'success' | 'warning' | 'error' | 'info';

export function StatusBadge({ children, tone = 'default' }: { children: string; tone?: Tone }) {
  return <Chip size="small" variant="outlined" color={tone} label={children}
    sx={{ maxWidth: '100%', height: 'auto', minHeight: 24, '& .MuiChip-label': { whiteSpace: 'normal', py: '2px' } }} />;
}

export function Feedback({ children, error = false, retry }: {
  children: ReactNode; error?: boolean; retry?: () => void;
}) {
  return <Alert severity={error ? 'error' : 'info'} role={error ? 'alert' : 'status'} icon={false}
    action={retry && <ActionButton size="small" onClick={retry}>Повторить</ActionButton>}
    sx={{ overflowWrap: 'anywhere', flexWrap: 'wrap' }}>
    {children}
  </Alert>;
}

export function DetailPanel({ open, title, onClose, children }: {
  open: boolean; title: string; onClose: () => void; children: ReactNode;
}) {
  const titleId = useId();
  const compact = useCompact();
  return <Drawer anchor="right" open={open} onClose={onClose} transitionDuration={0}
    slotProps={{ paper: {
      role: 'dialog', 'aria-modal': true, 'aria-labelledby': titleId,
      sx: { width: compact ? '100%' : 'min(640px, 100%)', overflow: 'hidden', colorScheme: 'dark' },
    } }}>
    <header className="ui-panel-header">
      <h2 id={titleId}>{title}</h2>
      <ActionButton onClick={onClose} autoFocus size="small">Закрыть</ActionButton>
    </header>
    <div className="ui-panel-content">{children}</div>
  </Drawer>;
}

export function FormDialog({ title, children, onClose }: {
  title: string; children: ReactNode; onClose: () => void;
}) {
  const titleId = useId();
  return <Dialog open transitionDuration={0} aria-labelledby={titleId}
    onClose={(_, reason) => { if (reason === 'escapeKeyDown') onClose(); }}>
    <DialogTitle id={titleId}>{title}</DialogTitle>
    <DialogContent>{children}</DialogContent>
  </Dialog>;
}

export function ConfirmAction({ title, children, onClose, onConfirm, label, danger = false, pending = false }: {
  title: string; children: ReactNode; onClose: () => void; onConfirm: () => void; label: string;
  danger?: boolean; pending?: boolean;
}) {
  const titleId = useId();
  const descriptionId = useId();
  return <Dialog open onClose={pending ? undefined : onClose} aria-labelledby={titleId} aria-describedby={descriptionId}>
    <DialogTitle id={titleId}>{title}</DialogTitle>
    <DialogContent id={descriptionId}>{children}</DialogContent>
    <DialogActions>
      <ActionButton autoFocus disabled={pending} onClick={onClose}>Отмена</ActionButton>
      <ActionButton variant="contained" disabled={pending} color={danger ? 'error' : 'primary'} onClick={onConfirm}>{label}</ActionButton>
    </DialogActions>
  </Dialog>;
}
