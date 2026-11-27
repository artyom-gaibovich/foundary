import { DataGrid, type DataGridProps, type GridValidRowModel } from '@mui/x-data-grid';
import { ruRU } from '@mui/x-data-grid/locales';
import { styleNonce } from './theme';

const locale = ruRU.components.MuiDataGrid.defaultProps.localeText;
export const gridPageSize = 25;
const pagination = { pagination: { paginationModel: { page: 0, pageSize: gridPageSize } } };
const rowHeight = 60;

export function RecordsTable<Row extends GridValidRowModel>({ emptyMessage, ...props }: DataGridProps<Row> & {
  emptyMessage: string;
}) {
  const contentHeight = Math.max(210, 114 + (props.rows?.length ?? 0) * rowHeight);
  return <div className="ui-records-table" aria-busy={props.loading}
    style={{ height: `min(clamp(260px, 48vh, 560px), ${contentHeight}px)` }}>
    <DataGrid {...props} nonce={styleNonce}
      localeText={{
        ...locale, noRowsLabel: emptyMessage, noResultsOverlayLabel: emptyMessage,
        checkboxSelectionSelectAllRows: 'Выбрать строки текущей страницы',
        checkboxSelectionUnselectAllRows: 'Снять выделение строк текущей страницы',
        paginationDisplayedRows: ({ from, to, count }) =>
          count === -1 ? `${from}–${to} из более чем ${to}` : `${from}–${to} из ${count}`,
        ...props.localeText,
      }}
      initialState={pagination} pageSizeOptions={[gridPageSize]} pagination
      disableColumnMenu disableColumnResize disableRowSelectionOnClick hideFooterSelectedRowCount
      rowHeight={rowHeight}
      slotProps={{ loadingOverlay: { variant: 'skeleton', noRowsVariant: 'skeleton' } }}
      sx={theme => ({
        bgcolor: 'background.paper',
        borderColor: 'divider',
        '--DataGrid-containerBackground': theme.palette.background.paper,
        '& .MuiDataGrid-cell:focus-within, & .MuiDataGrid-columnHeader:focus-within': {
          outlineColor: 'primary.main',
        },
        '& .MuiDataGrid-cell': { display: 'flex', alignItems: 'center' },
        '& .MuiDataGrid-overlay': { whiteSpace: 'normal', textAlign: 'center', px: 2 },
        '& .MuiTablePagination-toolbar': { pl: 1, pr: .5 },
        '& .MuiTablePagination-actions': { ml: 1 },
      })}
    />
  </div>;
}
