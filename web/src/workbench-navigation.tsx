import { useEffect, useId, useLayoutEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";

export type WorkbenchCommand = {
  id: string; title: string; detail?: string; terms?: string; run: () => void;
};

export function WorkbenchDialog({ title, onClose, children, className }: {
  title: string; onClose: () => void; children: ReactNode; className?: string;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const heading = useId();
  useLayoutEffect(() => {
    const dialog = ref.current!;
    const opener = document.activeElement;
    dialog.showModal();
    dialog.querySelector<HTMLElement>("[data-initial-focus]")?.focus();
    return () => {
      dialog.close();
      if (opener instanceof HTMLElement && opener.isConnected) opener.focus({ preventScroll: true });
    };
  }, []);
  return <dialog ref={ref} className={className} aria-labelledby={heading}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onClick={event => {
      if (event.target !== event.currentTarget) return;
      const box = event.currentTarget.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) onClose();
    }}>
    <header className="panel-title"><h2 id={heading}>{title}</h2><button type="button" onClick={onClose}>关闭</button></header>
    {children}
  </dialog>;
}

export function CommandPalette({ commands, close }: { commands: WorkbenchCommand[]; close: () => void }) {
  const [query, setQuery] = useState("");
  const [index, setIndex] = useState(0);
  const list = useId();
  const results = commands.filter(command => query.trim().toLocaleLowerCase().split(/\s+/).every(word =>
    [command.title, command.detail, command.terms].join(" ").toLocaleLowerCase().includes(word)));
  const selected = results[index];
  const selectedId = selected ? list + "-" + selected.id : undefined;

  useEffect(() => {
    if (selectedId) document.getElementById(selectedId)?.scrollIntoView({ block: "nearest" });
  }, [selectedId]);

  function run(command: WorkbenchCommand) {
    close();
    window.requestAnimationFrame(command.run);
  }

  function keyboard(event: KeyboardEvent<HTMLInputElement>) {
    if (event.nativeEvent.isComposing || !results.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      const movement = event.key === "ArrowDown" ? 1 : -1;
      setIndex(current => (current + movement + results.length) % results.length);
    } else if (event.key === "Enter" && selected) {
      event.preventDefault();
      run(selected);
    }
  }

  return <WorkbenchDialog title="工作台指令" onClose={close} className="command-dialog">
    <label className="command-query">你想做什么？
      <input data-initial-focus role="combobox" aria-autocomplete="list" aria-expanded="true"
        aria-controls={list} aria-activedescendant={selectedId} placeholder="搜索动作、项目或运行名"
        value={query} onKeyDown={keyboard} onChange={event => { setQuery(event.target.value); setIndex(0); }} />
    </label>
    <ul id={list} role="listbox" aria-label="匹配的工作台指令" className="command-list">
      {results.map((command, position) => <li key={command.id} id={list + "-" + command.id} role="option"
        aria-selected={position === index} onPointerMove={() => setIndex(position)} onClick={() => run(command)}>
        <strong>{command.title}</strong>{command.detail && <small>{command.detail}</small>}
      </li>)}
    </ul>
    {!results.length && <p className="empty muted" role="status">没有匹配的指令。试试「比较」「复盘」或项目名称。</p>}
    <p className="command-help"><kbd>↑</kbd> <kbd>↓</kbd> 选择 <kbd>Enter</kbd> 执行 <kbd>Esc</kbd> 关闭</p>
  </WorkbenchDialog>;
}
