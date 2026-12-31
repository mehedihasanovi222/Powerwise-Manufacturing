export function FormField({
  id,
  label,
  type = 'text',
  value,
  onChange,
  placeholder,
  error,
  hint,
  required = false,
  disabled = false,
  unit,
  min,
  max,
  step,
  autoComplete,
  endAdornment,
}) {
  return (
    <div className="flex flex-col gap-1.5 min-w-0">
      <label htmlFor={id} className="text-xs font-medium text-pw-ink">
        {label}
        {required && <span className="text-pw-danger ml-1" aria-hidden="true">*</span>}
      </label>
      <div className="relative flex items-center">
        <input
          id={id}
          name={id}
          type={type}
          value={value}
          onChange={onChange}
          placeholder={placeholder}
          disabled={disabled}
          min={min}
          max={max}
          step={step}
          autoComplete={autoComplete}
          aria-invalid={Boolean(error)}
          aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined}
          className={`w-full h-9 px-3 text-sm text-pw-ink bg-pw-surface border rounded-md transition-colors placeholder:text-pw-ink-muted/70 disabled:bg-pw-subtle disabled:text-pw-ink-muted disabled:cursor-not-allowed ${
            endAdornment
              ? 'pr-12'
              : unit
                ? unit.length >= 5
                  ? 'pr-20'
                  : 'pr-14'
                : ''
          } ${
            error
              ? 'border-pw-danger focus:border-pw-danger'
              : 'border-pw-border hover:border-pw-border-strong focus:border-pw-accent'
          }`}
        />
        {unit && !endAdornment && (
          <span className="absolute right-3 text-xs font-mono text-pw-ink-muted pointer-events-none select-none">
            {unit}
          </span>
        )}
        {endAdornment && (
          <div className="absolute right-2 flex items-center">{endAdornment}</div>
        )}
      </div>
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
