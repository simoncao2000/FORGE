import { SHORTCUTS } from "../hooks/useShortcuts";
import { Button, Dialog, Kbd } from "../ui";

export function ShortcutSheet({ isOpen, onClose }: { isOpen: boolean; onClose: () => void }) {
  return (
    <Dialog isOpen={isOpen} onOpenChange={(open: boolean) => !open && onClose()} aria-label="Keyboard shortcuts">
      <h2 className="section-title">Keyboard shortcuts</h2>
      <div className="shortcuts-grid">
        {SHORTCUTS.map((s) => (
          <div className="shortcut-row" key={s.label}>
            <span>{s.label}</span>
            <span className="kbd-group">
              {s.keys.map((k) => (
                <Kbd key={k} keys={k} />
              ))}
            </span>
          </div>
        ))}
      </div>
      <div className="inline-actions">
        <Button label="Close" variant="secondary" onClick={onClose} />
      </div>
    </Dialog>
  );
}
