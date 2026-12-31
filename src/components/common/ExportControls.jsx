import { Download, Printer } from 'lucide-react';

export function ExportControls({
  onExportCsv,
  csvLabel = 'Export CSV',
  csvDisabled = false,
  onExportPdf,
  pdfLabel = 'Export PDF',
  pdfDisabled = false,
  disabledTitle = 'No available data to export',
}) {
  return (
    <div className="flex items-center gap-2 shrink-0 no-print">
      {onExportCsv && (
        <button
          type="button"
          onClick={onExportCsv}
          disabled={csvDisabled}
          title={csvDisabled ? disabledTitle : csvLabel}
          className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-45 disabled:cursor-not-allowed transition-colors whitespace-nowrap shrink-0 cursor-pointer"
        >
          <Download className="w-3.5 h-3.5" aria-hidden="true" />
          {csvLabel}
        </button>
      )}
      {onExportPdf && (
        <button
          type="button"
          onClick={onExportPdf}
          disabled={pdfDisabled}
          title={pdfDisabled ? disabledTitle : pdfLabel}
          className="inline-flex items-center gap-1.5 px-3 py-2 text-xs font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle disabled:opacity-45 disabled:cursor-not-allowed transition-colors whitespace-nowrap shrink-0 cursor-pointer"
        >
          <Printer className="w-3.5 h-3.5" aria-hidden="true" />
          {pdfLabel}
        </button>
      )}
    </div>
  );
}
