export function SelectField({
  id,
  label,
  value,
  onChange,
  options = [],
  error,
  hint,
  required = false,
  disabled = false,
}) {
  return (
    <div className="flex flex-col gap-1.5 min-w-0">
      <label htmlFor={id} className="text-xs font-medium text-pw-ink">
        {label}
        {required && <span className="text-pw-danger ml-1" aria-hidden="true">*</span>}
      </label>
      <select
        id={id}
        name={id}
        value={value}
        onChange={onChange}
        disabled={disabled}
        aria-invalid={Boolean(error)}
        aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined}
        className={`w-full h-9 px-3 text-sm text-pw-ink bg-pw-surface border rounded-md transition-colors disabled:bg-pw-subtle disabled:text-pw-ink-muted disabled:cursor-not-allowed ${
          error
            ? 'border-pw-danger focus:border-pw-danger'
            : 'border-pw-border hover:border-pw-border-strong focus:border-pw-accent'
        }`}
      >
        {options.map((opt) => (
          <option key={opt.value} value={opt.value} disabled={opt.disabled}>
            {opt.label}
          </option>
        ))}
      </select>
      {error && (
        <p id={`${id}-error`} className="text-xs text-pw-danger" role="alert">
          {error}
        </p>
      )}
      {!error && hint && (
        <p id={`${id}-hint`} className="text-xs text-pw-ink-muted">
          {hint}
        </p>
      )}
    </div>
  );
}
