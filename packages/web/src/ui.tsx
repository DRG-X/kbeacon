import {
  memo,
  useCallback,
  useLayoutEffect,
  useRef,
  type KeyboardEvent,
  type ReactNode,
} from "react";
import { useVirtualizer, type VirtualItem } from "@tanstack/react-virtual";
import {
  CircleAlert,
  CircleCheck,
  CircleHelp,
  Info,
  Search,
  TriangleAlert,
} from "lucide-react";

export function Severity({ severity }: { severity: string }) {
  const Icon =
    severity === "critical" || severity === "error" || severity === "fatal"
      ? CircleAlert
      : severity === "warning"
        ? TriangleAlert
        : severity === "info"
          ? Info
          : severity === "ok"
            ? CircleCheck
            : CircleHelp;
  return (
    <span className="badge severity" data-severity={severity}>
      <Icon aria-hidden="true" size={14} />
      {severity}
    </span>
  );
}

export function SearchField({
  label,
  value,
  onChange,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
}) {
  return (
    <label className="search-field">
      <Search aria-hidden="true" size={16} />
      <span className="sr-only">{label}</span>
      <input
        type="search"
        placeholder={label}
        value={value}
        onChange={(event) => onChange(event.target.value)}
      />
    </label>
  );
}

export function Empty({
  title,
  children,
}: {
  title: string;
  children: ReactNode;
}) {
  return (
    <div className="empty">
      <h2>{title}</h2>
      <p>{children}</p>
    </div>
  );
}

export function Details({
  values,
}: {
  values: readonly (readonly [string, ReactNode])[];
}) {
  return (
    <dl className="details">
      {values.map(([name, value]) => (
        <div key={name}>
          <dt>{name}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

export type TableRow = {
  id: string;
  label: string;
  cells: readonly ReactNode[] | (() => readonly ReactNode[]);
};

const VisibleTableRow = memo(function VisibleTableRow({
  row,
  item,
  selected,
  onSelect,
}: {
  row: TableRow;
  item: VirtualItem;
  selected: boolean;
  onSelect: (id: string) => void;
}) {
  const cells = typeof row.cells === "function" ? row.cells() : row.cells;
  return (
    <div
      className="table-row data-row"
      data-selected={selected || undefined}
      role="row"
      aria-rowindex={item.index + 2}
      style={{ height: item.size, top: item.start }}
    >
      <div role="cell">
        <button
          type="button"
          className="entity"
          data-row-index={item.index}
          aria-pressed={selected}
          onClick={() => onSelect(row.id)}
          title={row.label}
        >
          {row.label}
        </button>
      </div>
      {cells.map((cell, index) => (
        <div key={index} role="cell">
          {cell}
        </div>
      ))}
    </div>
  );
});

export function DataTable({
  label,
  columns,
  rows,
  onSelect,
  selected,
}: {
  label: string;
  columns: readonly string[];
  rows: readonly TableRow[];
  onSelect: (id: string) => void;
  selected?: string | undefined;
}) {
  const scroll = useRef<HTMLDivElement>(null);
  const focusIndex = useRef<number | undefined>();
  const itemKey = useCallback(
    (index: number) => rows[index]?.id ?? index,
    [rows],
  );
  const virtualizer = useVirtualizer({
    count: rows.length,
    estimateSize: () => 46,
    getScrollElement: () => scroll.current,
    getItemKey: itemKey,
    overscan: 7,
  });
  const visible = virtualizer.getVirtualItems();

  function focusVisibleRow() {
    const pending = focusIndex.current;
    if (pending === undefined) return;
    const target = scroll.current?.querySelector<HTMLButtonElement>(
      `[data-row-index="${pending}"]`,
    );
    if (target) {
      target.focus({ preventScroll: true });
      focusIndex.current = undefined;
    }
  }

  useLayoutEffect(focusVisibleRow);

  function moveFocus(event: KeyboardEvent<HTMLDivElement>) {
    if (!rows.length) return;
    const current = (event.target as HTMLElement).closest<HTMLButtonElement>(
      "[data-row-index]",
    );
    if (event.key === "ArrowDown") {
      focusIndex.current = Math.min(
        Number(current?.dataset.rowIndex ?? -1) + 1,
        rows.length - 1,
      );
    } else if (event.key === "ArrowUp") {
      focusIndex.current = Math.max(
        Number(current?.dataset.rowIndex ?? 0) - 1,
        0,
      );
    } else if (event.key === "Home") {
      focusIndex.current = 0;
    } else if (event.key === "End") {
      focusIndex.current = rows.length - 1;
    } else {
      return;
    }
    event.preventDefault();
    virtualizer.scrollToIndex(focusIndex.current, { align: "auto" });
    focusVisibleRow();
  }

  return (
    <div className="table-scroll" ref={scroll} onKeyDown={moveFocus}>
      <div
        className="data-table"
        role="table"
        aria-label={label}
        aria-rowcount={rows.length + 1}
        style={{ "--table-columns": columns.length } as React.CSSProperties}
      >
        <div className="data-head table-row" role="row" aria-rowindex={1}>
          {columns.map((column) => (
            <div role="columnheader" key={column}>
              {column}
            </div>
          ))}
        </div>
        <div
          className="virtual-body"
          role="rowgroup"
          style={{ height: virtualizer.getTotalSize() }}
        >
          {visible.map((item) => {
            const row = rows[item.index];
            if (!row) return null;
            return (
              <VisibleTableRow
                key={item.key}
                row={row}
                item={item}
                selected={selected === row.id}
                onSelect={onSelect}
              />
            );
          })}
        </div>
      </div>
    </div>
  );
}
