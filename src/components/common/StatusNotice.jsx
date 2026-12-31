import { Info, AlertTriangle, CheckCircle2, Plug } from 'lucide-react';

const VARIANT_CONFIG = {
  info: {
    container: 'bg-pw-subtle border-pw-border text-pw-ink-secondary',
    title: 'text-pw-ink',
    icon: Info,
    iconColor: 'text-pw-slate',
  },
  warning: {
    container: 'bg-pw-warn-soft border-pw-warn-border text-pw-ink-secondary',
    title: 'text-pw-warn',
    icon: AlertTriangle,
    iconColor: 'text-pw-warn',
  },
  success: {
    container: 'bg-pw-accent-soft border-pw-accent-border text-pw-ink-secondary',
    title: 'text-pw-accent',
    icon: CheckCircle2,
    iconColor: 'text-pw-accent',
  },
  integration: {
    container: 'bg-pw-surface border-pw-border text-pw-ink-secondary',
    title: 'text-pw-ink',
    icon: Plug,
    iconColor: 'text-pw-slate',
  },
};

export function StatusNotice({ variant = 'info', title, children, action }) {
  const config = VARIANT_CONFIG[variant] || VARIANT_CONFIG.info;
  const Icon = config.icon;

  return (
    <div className={`flex flex-col sm:flex-row sm:items-start gap-3 px-4 py-3 border rounded-lg ${config.container}`}>
      <Icon className={`w-4 h-4 shrink-0 mt-0.5 ${config.iconColor}`} strokeWidth={1.8} aria-hidden="true" />
      <div className="flex-1 min-w-0 text-sm leading-relaxed">
        {title && <p className={`font-semibold text-xs mb-0.5 ${config.title}`}>{title}</p>}
        <div>{children}</div>
      </div>
      {action && <div className="shrink-0 sm:self-center">{action}</div>}
    </div>
  );
}
