import React, { useCallback, useEffect, useRef, useState } from 'react';
import { X } from 'lucide-react';
import { cn } from '../lib/cn';

/* -------------------------------------------------------------------------- */
/* Dismiss behaviour: click-outside + Escape. Used by every popover/drawer.    */
/* -------------------------------------------------------------------------- */

export function useDismiss(
  open: boolean,
  onClose: () => void,
  refs: React.RefObject<HTMLElement | null>[]
) {
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    if (!open) return;
    const onDown = (e: MouseEvent) => {
      const target = e.target as Node;
      if (refs.some((r) => r.current && r.current.contains(target))) return;
      closeRef.current();
    };
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') closeRef.current();
    };
    document.addEventListener('mousedown', onDown);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onDown);
      document.removeEventListener('keydown', onKey);
    };
    // refs are stable ref objects
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
}

/* -------------------------------------------------------------------------- */
/* Panel                                                                       */
/* -------------------------------------------------------------------------- */

interface PanelProps {
  title?: React.ReactNode;
  description?: React.ReactNode;
  icon?: React.ReactNode;
  actions?: React.ReactNode;
  children?: React.ReactNode;
  className?: string;
  bodyClassName?: string;
  flush?: boolean;
}

export const Panel: React.FC<PanelProps> = ({
  title,
  description,
  icon,
  actions,
  children,
  className,
  bodyClassName,
  flush,
}) => (
  <section className={cn('min-w-0 rounded-lg border border-line bg-panel', className)}>
    {(title || actions) && (
      <header className="flex min-h-[44px] flex-wrap items-center justify-between gap-2 border-b border-line px-3 py-1.5 sm:px-4">
        <div className="flex min-w-0 items-center gap-2">
          {icon && <span className="text-fg-3 [&>svg]:h-3.5 [&>svg]:w-3.5">{icon}</span>}
          {title && <h2 className="truncate text-sm font-medium text-fg">{title}</h2>}
          {description && (
            <span className="hidden truncate text-xs text-fg-3 sm:inline">{description}</span>
          )}
        </div>
        {actions && <div className="flex shrink-0 flex-wrap items-center gap-1.5">{actions}</div>}
      </header>
    )}
    <div className={cn(!flush && 'p-3 sm:p-4', bodyClassName)}>{children}</div>
  </section>
);

/* -------------------------------------------------------------------------- */
/* Button                                                                      */
/* -------------------------------------------------------------------------- */

type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'up' | 'down' | 'accent';
type ButtonSize = 'xs' | 'sm' | 'md' | 'lg';

const buttonVariant: Record<ButtonVariant, string> = {
  primary: 'bg-fg text-canvas hover:bg-white',
  secondary: 'bg-raised text-fg border border-line hover:bg-hover hover:border-line-strong',
  ghost: 'text-fg-2 hover:bg-hover hover:text-fg',
  up: 'bg-up text-canvas hover:brightness-110',
  down: 'bg-down text-white hover:brightness-110',
  accent: 'bg-accent text-white hover:brightness-110',
};

const buttonSize: Record<ButtonSize, string> = {
  xs: 'h-6 px-2 text-xs gap-1',
  sm: 'h-7 px-2.5 text-xs gap-1.5',
  md: 'h-8 px-3 text-sm gap-1.5',
  lg: 'h-10 px-4 text-sm gap-2',
};

export const Button = React.forwardRef<
  HTMLButtonElement,
  React.ButtonHTMLAttributes<HTMLButtonElement> & {
    variant?: ButtonVariant;
    size?: ButtonSize;
  }
>(({ variant = 'secondary', size = 'md', className, type = 'button', ...rest }, ref) => (
  <button
    ref={ref}
    type={type}
    className={cn(
      'inline-flex shrink-0 items-center justify-center whitespace-nowrap rounded-md font-medium transition-[background-color,border-color,color,filter] disabled:pointer-events-none disabled:opacity-40 [&>svg]:h-3.5 [&>svg]:w-3.5',
      buttonVariant[variant],
      buttonSize[size],
      className
    )}
    {...rest}
  />
));
Button.displayName = 'Button';

export const IconButton: React.FC<
  React.ButtonHTMLAttributes<HTMLButtonElement> & { label: string; size?: 'sm' | 'md' }
> = ({ label, size = 'md', className, children, ...rest }) => (
  <button
    type="button"
    aria-label={label}
    title={label}
    className={cn(
      'inline-flex shrink-0 items-center justify-center rounded-md text-fg-3 transition-colors hover:bg-hover hover:text-fg [&>svg]:h-4 [&>svg]:w-4',
      size === 'sm' ? 'h-6 w-6' : 'h-8 w-8',
      className
    )}
    {...rest}
  >
    {children}
  </button>
);

export const CloseButton: React.FC<{ onClick: () => void; className?: string }> = ({
  onClick,
  className,
}) => (
  <IconButton label="Close" size="sm" onClick={onClick} className={className}>
    <X />
  </IconButton>
);

/* -------------------------------------------------------------------------- */
/* Badge / Dot / Kbd                                                           */
/* -------------------------------------------------------------------------- */

export type Tone = 'neutral' | 'up' | 'down' | 'warn' | 'accent';

const badgeTone: Record<Tone, string> = {
  neutral: 'bg-white/[0.06] text-fg-2',
  up: 'bg-up/12 text-up',
  down: 'bg-down/12 text-down',
  warn: 'bg-warn/12 text-warn',
  accent: 'bg-accent/15 text-accent',
};

export const Badge: React.FC<{
  tone?: Tone;
  className?: string;
  children: React.ReactNode;
}> = ({ tone = 'neutral', className, children }) => (
  <span
    className={cn(
      'inline-flex h-5 shrink-0 items-center gap-1 whitespace-nowrap rounded px-1.5 text-2xs font-medium',
      badgeTone[tone],
      className
    )}
  >
    {children}
  </span>
);

const dotTone: Record<Tone, string> = {
  neutral: 'bg-fg-3',
  up: 'bg-up',
  down: 'bg-down',
  warn: 'bg-warn',
  accent: 'bg-accent',
};

export const Dot: React.FC<{ tone?: Tone; pulse?: boolean; className?: string }> = ({
  tone = 'neutral',
  pulse,
  className,
}) => (
  <span className={cn('relative inline-flex h-1.5 w-1.5 shrink-0', className)}>
    {pulse && (
      <span className={cn('absolute inset-0 rounded-full animate-soft-ping', dotTone[tone])} />
    )}
    <span className={cn('relative inline-flex h-1.5 w-1.5 rounded-full', dotTone[tone])} />
  </span>
);

export const Kbd: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <kbd className="inline-flex h-4 min-w-[16px] items-center justify-center rounded border border-line bg-canvas px-1 font-sans text-[10px] font-medium text-fg-3">
    {children}
  </kbd>
);

/* -------------------------------------------------------------------------- */
/* Segmented control & Switch                                                  */
/* -------------------------------------------------------------------------- */

export function Segmented<T extends string>({
  value,
  onChange,
  options,
  size = 'sm',
  className,
}: {
  value: T;
  onChange: (v: T) => void;
  options: { value: T; label: React.ReactNode; tone?: Tone }[];
  size?: 'sm' | 'md';
  className?: string;
}) {
  return (
    <div
      className={cn(
        'inline-flex items-center rounded-md border border-line bg-canvas p-0.5',
        className
      )}
    >
      {options.map((o) => {
        const active = o.value === value;
        const toneActive =
          o.tone === 'up'
            ? 'bg-up text-canvas'
            : o.tone === 'down'
            ? 'bg-down text-white'
            : 'bg-raised text-fg shadow-[0_0_0_1px_rgb(255_255_255/0.06)]';
        return (
          <button
            key={o.value}
            type="button"
            onClick={() => onChange(o.value)}
            className={cn(
              'inline-flex flex-1 items-center justify-center gap-1 rounded-[5px] font-medium transition-colors',
              size === 'sm' ? 'h-6 px-2 text-xs' : 'h-7 px-3 text-sm',
              active ? toneActive : 'text-fg-3 hover:text-fg'
            )}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

export const Switch: React.FC<{
  checked: boolean;
  onChange: (v: boolean) => void;
  label?: string;
}> = ({ checked, onChange, label }) => (
  <button
    type="button"
    role="switch"
    aria-checked={checked}
    aria-label={label}
    onClick={() => onChange(!checked)}
    className={cn(
      'relative inline-flex h-[18px] w-8 shrink-0 items-center rounded-full transition-colors',
      checked ? 'bg-up' : 'bg-white/[0.12]'
    )}
  >
    <span
      className={cn(
        'inline-block h-3.5 w-3.5 rounded-full bg-white shadow transition-transform',
        checked ? 'translate-x-[16px]' : 'translate-x-[2px]'
      )}
    />
  </button>
);

/* -------------------------------------------------------------------------- */
/* Stat                                                                        */
/* -------------------------------------------------------------------------- */

export const Stat: React.FC<{
  label: React.ReactNode;
  value: React.ReactNode;
  sub?: React.ReactNode;
  tone?: 'up' | 'down' | 'neutral';
  className?: string;
  children?: React.ReactNode;
}> = ({ label, value, sub, tone = 'neutral', className, children }) => (
  <div className={cn('min-w-0', className)}>
    <div className="label truncate">{label}</div>
    <div
      className={cn(
        'num mt-1 truncate text-lg font-semibold tracking-tight',
        tone === 'up' ? 'text-up' : tone === 'down' ? 'text-down' : 'text-fg'
      )}
    >
      {value}
    </div>
    {sub && <div className="num mt-0.5 truncate text-xs text-fg-3">{sub}</div>}
    {children}
  </div>
);

/* -------------------------------------------------------------------------- */
/* Popover (anchored dropdown)                                                 */
/* -------------------------------------------------------------------------- */

export function Popover({
  trigger,
  children,
  align = 'left',
  width = 'w-72',
  mobileSheet = false,
  className,
}: {
  trigger: (state: { open: boolean; toggle: () => void }) => React.ReactNode;
  children: (close: () => void) => React.ReactNode;
  align?: 'left' | 'right';
  width?: string;
  mobileSheet?: boolean;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const ref = useRef<HTMLDivElement>(null);
  const close = useCallback(() => setOpen(false), []);
  const toggle = useCallback(() => setOpen((o) => !o), []);
  useDismiss(open, close, [ref]);

  return (
    <div ref={ref} className="relative">
      {trigger({ open, toggle })}
      {open && (
        <div
          className={cn(
            'z-50 animate-fade-in rounded-lg bg-raised p-1 shadow-pop max-w-[calc(100vw-24px)]',
            mobileSheet
              ? 'max-sm:fixed max-sm:inset-x-3 max-sm:top-[60px] max-sm:w-auto sm:absolute sm:top-full sm:mt-1.5'
              : 'absolute top-full mt-1.5',
            align === 'right' ? (mobileSheet ? 'sm:right-0' : 'right-0') : mobileSheet ? 'sm:left-0' : 'left-0',
            width,
            className
          )}
        >
          {children(close)}
        </div>
      )}
    </div>
  );
}

export const MenuItem: React.FC<{
  icon?: React.ReactNode;
  label: React.ReactNode;
  hint?: React.ReactNode;
  right?: React.ReactNode;
  active?: boolean;
  danger?: boolean;
  onClick?: () => void;
}> = ({ icon, label, hint, right, active, danger, onClick }) => (
  <button
    type="button"
    onClick={onClick}
    className={cn(
      'flex w-full items-center gap-2.5 rounded-md px-2.5 py-2 text-left transition-colors',
      active ? 'bg-white/[0.06]' : 'hover:bg-white/[0.04]',
      danger ? 'text-down' : 'text-fg'
    )}
  >
    {icon && (
      <span
        className={cn(
          'shrink-0 [&>svg]:h-4 [&>svg]:w-4',
          danger ? 'text-down' : active ? 'text-fg' : 'text-fg-3'
        )}
      >
        {icon}
      </span>
    )}
    <span className="min-w-0 flex-1">
      <span className="block truncate text-sm">{label}</span>
      {hint && <span className="block truncate text-xs text-fg-3">{hint}</span>}
    </span>
    {right && <span className="shrink-0">{right}</span>}
  </button>
);

export const MenuSeparator: React.FC = () => <div className="my-1 h-px bg-line" />;

export const MenuLabel: React.FC<{ children: React.ReactNode }> = ({ children }) => (
  <div className="px-2.5 pb-1 pt-2 text-2xs font-medium text-fg-3">{children}</div>
);

/* -------------------------------------------------------------------------- */
/* Empty / skeleton                                                            */
/* -------------------------------------------------------------------------- */

export const Empty: React.FC<{
  icon?: React.ReactNode;
  title: React.ReactNode;
  hint?: React.ReactNode;
  className?: string;
  children?: React.ReactNode;
}> = ({ icon, title, hint, className, children }) => (
  <div
    className={cn(
      'flex flex-col items-center justify-center gap-1.5 rounded-md border border-dashed border-line px-4 py-8 text-center',
      className
    )}
  >
    {icon && <div className="mb-1 text-fg-4 [&>svg]:h-5 [&>svg]:w-5">{icon}</div>}
    <div className="text-sm text-fg-2">{title}</div>
    {hint && <div className="max-w-sm text-xs text-fg-3">{hint}</div>}
    {children && <div className="mt-2">{children}</div>}
  </div>
);

export const Skeleton: React.FC<{ className?: string }> = ({ className }) => (
  <div className={cn('animate-pulse rounded bg-white/[0.04]', className)} />
);
