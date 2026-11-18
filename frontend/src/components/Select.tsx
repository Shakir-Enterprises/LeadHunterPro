import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Check, ChevronDown, Search } from "lucide-react";

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

/**
 * Select — the dark-themed replacement for native <select>.
 *
 * Native dropdowns open an OS-rendered WHITE list that ignores the page
 * theme entirely; on the dark UI the trade/state/city names were barely
 * readable. This component renders its own popover: dark background,
 * indigo highlight, check mark on the chosen row, and a filter box when
 * the list is long (50 states, many tags). Keyboard works like a native
 * select: arrows navigate, Enter picks, Esc closes.
 */
export function Select({
  value,
  onChange,
  options,
  placeholder = "Select…",
  className = "",
  filterable = false,
  disabled = false,
  ariaLabel,
}: {
  value: string;
  onChange: (value: string) => void;
  options: SelectOption[];
  placeholder?: string;
  /** Width/layout classes for the trigger button (w-full, w-auto, …). */
  className?: string;
  /** Force the in-popover filter box on/off. Default: on when >8 options. */
  filterable?: boolean;
  disabled?: boolean;
  ariaLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const listId = useId();
  const [query, setQuery] = useState("");
  const [active, setActive] = useState(0); // highlighted row while open
  const [flipUp, setFlipUp] = useState(false);
  const rootRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const filterRef = useRef<HTMLInputElement>(null);

  const showFilter = filterable || options.length > 8;
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return options;
    return options.filter((o) => o.label.toLowerCase().includes(q));
  }, [options, query]);

  const selected = options.find((o) => o.value === value);
  const activeOptionId = open && filtered[active] && !filtered[active].disabled ? `${listId}-option-${active}` : undefined;

  useEffect(() => { if (disabled) setOpen(false); }, [disabled]);

  function enabledIndex(start: number, direction: 1 | -1): number {
    for (let i = start; i >= 0 && i < filtered.length; i += direction) {
      if (!filtered[i].disabled) return i;
    }
    return -1;
  }

  // Close on outside click / Esc — a dropdown that traps focus is a bug.
  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    }
    function onKey(e: KeyboardEvent) {
      if (e.key === "Escape") {
        setOpen(false);
        rootRef.current?.querySelector("button")?.focus();
      }
    }
    document.addEventListener("mousedown", onDown);
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("mousedown", onDown);
      document.removeEventListener("keydown", onKey);
    };
  }, [open]);

  // Focus the filter box on open (typing filters immediately) and reset state on close.
  useEffect(() => {
    if (open) {
      setQuery("");
      const i = options.findIndex((o) => o.value === value);
      setActive(i >= 0 && !options[i].disabled ? i : options.findIndex((option) => !option.disabled));
      // Focus after the popover mounts.
      requestAnimationFrame(() => filterRef.current?.focus());
    }
  }, [open]); // eslint-disable-line react-hooks/exhaustive-deps

  // Flip the popover up when there is more room above than below.
  useLayoutEffect(() => {
    if (!open) return;
    const rect = rootRef.current?.getBoundingClientRect();
    if (!rect) return;
    const below = window.innerHeight - rect.bottom;
    setFlipUp(below < 240 && rect.top > below);
  }, [open]);

  // Keep the highlighted row visible while arrowing through a long list.
  useEffect(() => {
    const el = listRef.current?.children[active] as HTMLElement | undefined;
    el?.scrollIntoView({ block: "nearest" });
  }, [active]);

  function choose(opt: SelectOption) {
    if (disabled || opt.disabled) return;
    onChange(opt.value);
    setOpen(false);
    rootRef.current?.querySelector("button")?.focus();
  }

  function onKeyDown(e: React.KeyboardEvent) {
    if (disabled) return;
    if (!open) {
      if (e.key === "Enter" || e.key === " " || e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        setOpen(true);
      }
      return;
    }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setActive((i) => {
        const direction = e.key === "ArrowDown" ? 1 : -1;
        const next = enabledIndex(i < 0 ? (direction === 1 ? 0 : filtered.length - 1) : i + direction, direction);
        return next < 0 ? i : next;
      });
    } else if (e.key === "Enter") {
      e.preventDefault();
      const opt = filtered[active];
      if (opt) choose(opt);
    } else if (e.key === "Home" || e.key === "End") {
      e.preventDefault();
      setActive(enabledIndex(e.key === "Home" ? 0 : filtered.length - 1, e.key === "Home" ? 1 : -1));
    } else if (e.key === "Escape") {
      e.preventDefault();
      e.stopPropagation();
      setOpen(false);
      rootRef.current?.querySelector("button")?.focus();
    } else if (e.key === "Tab") {
      setOpen(false);
    }
  }

  return (
    <div ref={rootRef} className={`relative ${className}`} onKeyDown={onKeyDown}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOpen(false); }}>
      <button
        type="button"
        disabled={disabled}
        role={showFilter ? undefined : "combobox"}
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-label={ariaLabel || placeholder}
        aria-controls={open ? listId : undefined}
        aria-activedescendant={!showFilter ? activeOptionId : undefined}
        onClick={() => setOpen((v) => !v)}
        className={`select-trigger flex w-full items-center justify-between gap-2 rounded-lg border px-3.5 py-2.5 text-left text-[13px] outline-none transition-colors
          ${selected ? "text-slate-200" : "text-slate-500"}
          ${open ? "border-indigo-500/40 ring-2 ring-indigo-500/40" : "border-white/5 hover:border-white/10"}
          disabled:opacity-50 disabled:cursor-not-allowed`}
      >
        <span className="truncate">{selected ? selected.label : placeholder}</span>
        <ChevronDown
          className={`h-4 w-4 shrink-0 text-slate-500 transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      {open && (
        <div
          className={`select-popover absolute left-0 right-0 z-50 min-w-full rounded-lg border ${
            flipUp ? "bottom-full mb-1.5" : "top-full mt-1.5"
          }`}
        >
          {showFilter && (
            <div className="flex items-center gap-2 border-b border-white/5 px-3 py-2">
              <Search className="h-3.5 w-3.5 shrink-0 text-slate-500" />
              <input
                ref={filterRef}
                value={query}
                onChange={(e) => {
                  setQuery(e.target.value);
                  const nextOptions = options.filter((option) => option.label.toLowerCase().includes(e.target.value.trim().toLowerCase()));
                  setActive(nextOptions.findIndex((option) => !option.disabled));
                }}
                placeholder="Filter…"
                aria-label="Filter options"
                role="combobox"
                aria-expanded="true"
                aria-autocomplete="list"
                aria-controls={listId}
                aria-activedescendant={activeOptionId}
                className="w-full bg-transparent text-[12.5px] text-slate-200 placeholder:text-slate-600 outline-none"
              />
            </div>
          )}
          <ul id={listId} ref={listRef} role="listbox" aria-label={ariaLabel || placeholder} className="max-h-60 overflow-y-auto py-1">
            {filtered.map((o, i) => (
              <li
                key={o.value}
                id={`${listId}-option-${i}`}
                role="option"
                aria-selected={o.value === value}
                aria-disabled={o.disabled || undefined}
                onMouseDown={(event) => event.preventDefault()}
                onClick={() => choose(o)}
                onMouseEnter={() => { if (!o.disabled) setActive(i); }}
                className={`select-option flex cursor-pointer items-center justify-between gap-2 px-3 py-2 text-[13px] ${
                  o.disabled ? "cursor-not-allowed text-slate-600" : "text-slate-300"
                } ${i === active ? "bg-indigo-500/15" : ""} ${o.value === value ? "text-white" : ""}`}
              >
                <span className="truncate">{o.label}</span>
                {o.value === value && <Check className="h-3.5 w-3.5 shrink-0 text-indigo-400" />}
              </li>
            ))}
            {filtered.length === 0 && (
              <li role="presentation" className="px-3 py-3 text-[12.5px] text-slate-500">No matches.</li>
            )}
          </ul>
        </div>
      )}
    </div>
  );
}

/**
 * Combobox — the dark-themed replacement for <datalist>. A free-text input
 * (type a brand-new folder name) that also offers the existing options in a
 * dark dropdown as you type. Native datalist popups are OS-white, same
 * problem as native selects.
 */
export function Combobox({
  value,
  onChange,
  options,
  placeholder,
  className = "",
}: {
  value: string;
  onChange: (value: string) => void;
  /** Suggestion strings (existing folder/tag names). */
  options: string[];
  placeholder?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(-1);
  const listId = useId();
  const rootRef = useRef<HTMLDivElement>(null);
  const listRef = useRef<HTMLUListElement>(null);

  const q = value.trim();
  const suggestions = useMemo(() => {
    // Folder names are case-sensitive in storage. Keep suggestions exact-case
    // so typing "abc" never steers a user into an existing "ABC" folder.
    const pool = q ? options.filter((o) => o.includes(q)) : options;
    return pool.slice(0, 8);
  }, [options, q]);

  const showSuggestions = open && (suggestions.length > 0 || Boolean(q && !options.includes(q)));
  const activeSuggestion = active >= 0 && active < suggestions.length ? active : -1;
  const activeOptionId = showSuggestions && activeSuggestion >= 0 ? `${listId}-option-${activeSuggestion}` : undefined;

  useEffect(() => {
    if (activeOptionId) listRef.current?.querySelector<HTMLElement>(`[id="${activeOptionId}"]`)?.scrollIntoView({ block: "nearest" });
  }, [activeOptionId]);

  function choose(suggestion: string) {
    onChange(suggestion);
    setActive(-1);
    setOpen(false);
    rootRef.current?.querySelector("input")?.focus();
  }

  function onKeyDown(event: React.KeyboardEvent<HTMLInputElement>) {
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (!suggestions.length) return;
      event.preventDefault();
      setOpen(true);
      setActive((index) => event.key === "ArrowDown" ? Math.min(suggestions.length - 1, index + 1)
        : index <= 0 ? suggestions.length - 1 : index - 1);
    } else if (event.key === "Enter" && showSuggestions && activeSuggestion >= 0) {
      event.preventDefault();
      choose(suggestions[activeSuggestion]);
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
      setActive(-1);
    } else if (event.key === "Tab") {
      setOpen(false);
      setActive(-1);
    }
  }

  useEffect(() => {
    if (!open) return;
    function onDown(e: MouseEvent) {
      if (!rootRef.current?.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onDown);
    return () => document.removeEventListener("mousedown", onDown);
  }, [open]);

  return (
    <div ref={rootRef} className={`relative ${className}`}
      onBlur={(event) => { if (!event.currentTarget.contains(event.relatedTarget as Node | null)) { setOpen(false); setActive(-1); } }}>
      <input
        value={value}
        onChange={(e) => {
          onChange(e.target.value);
          setOpen(true);
          setActive(-1);
        }}
        onFocus={() => setOpen(true)}
        onKeyDown={onKeyDown}
        role="combobox"
        aria-label={placeholder || "Choose or enter a name"}
        aria-expanded={showSuggestions}
        aria-autocomplete="list"
        aria-controls={showSuggestions ? listId : undefined}
        aria-activedescendant={activeOptionId}
        placeholder={placeholder}
        className="w-full rounded-lg border border-white/5 bg-white/[0.04] px-3.5 py-2.5 text-[13px] text-slate-300 placeholder:text-slate-500 outline-none focus:border-indigo-500/40 focus:ring-2 focus:ring-indigo-500/40"
      />
      {showSuggestions && (
        <ul id={listId} ref={listRef} role="listbox" aria-label={placeholder || "Name suggestions"} className="absolute left-0 right-0 top-full z-50 mt-1.5 max-h-48 overflow-y-auto rounded-lg border border-white/10 bg-[#0d1117] py-1 shadow-2xl shadow-black/60">
          {q && !options.includes(q) && (
            <li role="presentation" className="border-b border-white/10 px-3 py-2 text-[12px] text-indigo-200">
              Use exact name “{q}” — press Save/Apply below
            </li>
          )}
          {suggestions.map((s, index) => (
            <li
              key={s}
              id={`${listId}-option-${index}`}
              role="option"
              aria-selected={activeSuggestion === index}
              onMouseDown={(event) => event.preventDefault()}
              onMouseEnter={() => setActive(index)}
              onClick={() => choose(s)}
              className={`cursor-pointer truncate px-3 py-2 text-[13px] text-slate-300 hover:bg-indigo-500/15 ${activeSuggestion === index ? "bg-indigo-500/15" : ""}`}
            >
              {s}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
