import { useState, useMemo } from 'react';
import { ArrowUpDown, ArrowUp, ArrowDown, ChevronLeft, ChevronRight } from 'lucide-react';
import { LoadingState } from '../common/LoadingState.jsx';
import { ErrorState } from '../common/ErrorState.jsx';

export function DataTable({
  columns,
  rows = [],
  pageSize = 10,
  loading = false,
  error = null,
  emptyState = null,
  onRowClick,
  selectedRowId,
  initialSortKey = null,
  initialSortDir = 'asc',
  caption,
}) {
  const [sortKey, setSortKey] = useState(initialSortKey);
  const [sortDir, setSortDir] = useState(initialSortDir);
  const [page, setPage] = useState(1);

  const sortedRows = useMemo(() => {
    if (!sortKey) return rows;
    const col = columns.find((c) => c.key === sortKey);
    return [...rows].sort((a, b) => {
      const aVal = col?.sortValue ? col.sortValue(a) : a[sortKey];
      const bVal = col?.sortValue ? col.sortValue(b) : b[sortKey];

      if (aVal === null || aVal === undefined || aVal === '') return 1;
      if (bVal === null || bVal === undefined || bVal === '') return -1;

      if (typeof aVal === 'number' && typeof bVal === 'number') {
        return sortDir === 'asc' ? aVal - bVal : bVal - aVal;
      }

      const cmp = String(aVal).localeCompare(String(bVal), undefined, { numeric: true });
      return sortDir === 'asc' ? cmp : -cmp;
    });
  }, [rows, columns, sortKey, sortDir]);

  const totalPages = Math.max(1, Math.ceil(sortedRows.length / pageSize));
  const currentPage = Math.min(page, totalPages);

  const pageRows = useMemo(() => {
    const start = (currentPage - 1) * pageSize;
    return sortedRows.slice(start, start + pageSize);
  }, [sortedRows, currentPage, pageSize]);

  const handleSort = (key) => {
    if (sortKey === key) {
      setSortDir((prev) => (prev === 'asc' ? 'desc' : 'asc'));
    } else {
      setSortKey(key);
      setSortDir('asc');
    }
    setPage(1);
  };

  if (loading) {
    return <LoadingState rows={Math.min(pageSize, 6)} label="Loading records" />;
  }

  if (error) {
    return <ErrorState title="Table data error" message={error} />;
  }

  if (rows.length === 0) {
    return emptyState || null;
  }

  const startIndex = (currentPage - 1) * pageSize + 1;
  const endIndex = Math.min(currentPage * pageSize, sortedRows.length);

  return (
    <div className="w-full min-w-0">
      <div className="overflow-x-auto border border-pw-border rounded-lg bg-pw-surface">
        <table className="w-full border-collapse text-left text-sm">
          {caption && <caption className="sr-only">{caption}</caption>}
          <thead>
            <tr className="bg-pw-subtle/80 border-b border-pw-border">
              {columns.map((col) => {
                const isSorted = sortKey === col.key;
                return (
                  <th
                    key={col.key}
                    scope="col"
                    className={`px-3.5 py-2.5 text-xs font-semibold text-pw-ink-secondary whitespace-nowrap ${
                      col.align === 'right' ? 'text-right' : 'text-left'
                    }`}
                  >
                    {col.sortable !== false ? (
                      <button
                        type="button"
                        onClick={() => handleSort(col.key)}
                        className={`inline-flex items-center gap-1 hover:text-pw-ink transition-colors cursor-pointer ${
                          col.align === 'right' ? 'flex-row-reverse' : ''
                        }`}
                      >
                        <span>{col.label}</span>
                        {isSorted ? (
                          sortDir === 'asc' ? (
                            <ArrowUp className="w-3 h-3 text-pw-accent" aria-hidden="true" />
                          ) : (
                            <ArrowDown className="w-3 h-3 text-pw-accent" aria-hidden="true" />
                          )
                        ) : (
                          <ArrowUpDown className="w-3 h-3 text-pw-ink-muted/60" aria-hidden="true" />
                        )}
                      </button>
                    ) : (
                      col.label
                    )}
                  </th>
                );
              })}
            </tr>
          </thead>
          <tbody className="divide-y divide-pw-border">
            {pageRows.map((row, idx) => {
              const rowKey = row.id ?? `row-${idx}`;
              const isSelected = selectedRowId && rowKey === selectedRowId;
              return (
                <tr
                  key={rowKey}
                  onClick={onRowClick ? () => onRowClick(row) : undefined}
                  className={`transition-colors ${
                    onRowClick ? 'cursor-pointer hover:bg-pw-subtle/70' : 'hover:bg-pw-subtle/40'
                  } ${isSelected ? 'bg-pw-accent-soft/70' : ''}`}
                >
                  {columns.map((col) => (
                    <td
                      key={col.key}
                      className={`px-3.5 py-2.5 text-xs sm:text-[13px] whitespace-nowrap ${
                        col.align === 'right' ? 'text-right font-mono tabular-nums' : 'text-left'
                      } ${col.mono ? 'font-mono tabular-nums' : ''} text-pw-ink`}
                    >
                      {col.render ? col.render(row) : row[col.key] ?? '—'}
                    </td>
                  ))}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {sortedRows.length > pageSize && (
        <div className="mt-3 flex flex-col sm:flex-row sm:items-center justify-between gap-2 text-xs text-pw-ink-muted no-print">
          <p className="tabular-nums">
            Showing {startIndex}–{endIndex} of {sortedRows.length.toLocaleString()} records
          </p>
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={() => setPage((p) => Math.max(1, p - 1))}
              disabled={currentPage <= 1}
              aria-label="Previous page"
              className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              <ChevronLeft className="w-3.5 h-3.5" aria-hidden="true" />
              Prev
            </button>
            <span className="px-2 font-mono tabular-nums text-pw-ink-secondary">
              {currentPage} / {totalPages}
            </span>
            <button
              type="button"
              onClick={() => setPage((p) => Math.min(totalPages, p + 1))}
              disabled={currentPage >= totalPages}
              aria-label="Next page"
              className="inline-flex items-center gap-1 px-2.5 py-1.5 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-40 disabled:cursor-not-allowed cursor-pointer"
            >
              Next
              <ChevronRight className="w-3.5 h-3.5" aria-hidden="true" />
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
