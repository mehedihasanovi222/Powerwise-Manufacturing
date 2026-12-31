import { Modal } from './Modal.jsx';

export function ConfirmDialog({
  open,
  title,
  message,
  confirmLabel = 'Confirm',
  cancelLabel = 'Cancel',
  variant = 'danger',
  onConfirm,
  onCancel,
}) {
  const confirmClasses =
    variant === 'danger'
      ? 'bg-pw-danger hover:bg-[#7F1D1D] text-white'
      : 'bg-pw-accent hover:bg-pw-accent-hover text-white';

  return (
    <Modal
      open={open}
      title={title}
      onClose={onCancel}
      maxWidth="max-w-md"
      footer={
        <>
          <button
            type="button"
            onClick={onCancel}
            className="px-4 py-2 text-sm font-medium text-pw-ink bg-pw-surface border border-pw-border rounded-md hover:bg-pw-subtle transition-colors whitespace-nowrap shrink-0 cursor-pointer"
          >
            {cancelLabel}
          </button>
          <button
            type="button"
            onClick={onConfirm}
            className={`px-4 py-2 text-sm font-medium rounded-md transition-colors whitespace-nowrap shrink-0 cursor-pointer ${confirmClasses}`}
          >
            {confirmLabel}
          </button>
        </>
      }
    >
      <p className="text-sm text-pw-ink-secondary leading-relaxed">{message}</p>
    </Modal>
  );
}
