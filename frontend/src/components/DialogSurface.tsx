import { useLayoutEffect, useRef, type CSSProperties, type ReactNode } from "react";

/** Native modality keeps focus inside the dialog while existing screens own its content. */
export function DialogSurface({ children, onClose, className = "", ariaLabel, labelledBy }: {
  children: ReactNode;
  onClose: () => void;
  className?: string;
  ariaLabel?: string;
  labelledBy?: string;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    const opener = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    dialog.showModal();
    return () => {
      if (dialog.open) dialog.close();
      if (opener?.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);

  // Reset the native dialog's content-sized box; caller classes keep the existing overlay.
  const viewportStyle: CSSProperties = {
    position: "fixed", inset: 0, width: "100%", height: "100dvh",
    maxWidth: "none", maxHeight: "none", margin: 0, border: 0,
    display: "flex", color: "inherit", overscrollBehavior: "contain",
  };

  return (
    <dialog
      ref={dialogRef}
      className={`dialog-surface ${className}`}
      style={viewportStyle}
      aria-label={labelledBy ? undefined : ariaLabel || "Dialog"}
      aria-labelledby={labelledBy}
      aria-modal="true"
      onCancel={(event) => { event.preventDefault(); onClose(); }}
      onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}
    >
      <style>{"dialog.dialog-surface::backdrop{background:transparent}"}</style>
      {children}
    </dialog>
  );
}
