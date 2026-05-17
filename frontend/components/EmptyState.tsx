import type { ReactNode } from "react";

export function EmptyState({
  icon,
  title,
  description,
}: {
  icon?: ReactNode;
  title: string;
  description?: string;
}) {
  return (
    <div className="flex h-full w-full flex-col items-center justify-center gap-2 p-8 text-center">
      {icon ? <div className="text-zinc-400">{icon}</div> : null}
      <p className="text-sm font-medium text-zinc-700">{title}</p>
      {description ? (
        <p className="max-w-xs text-xs text-zinc-500">{description}</p>
      ) : null}
    </div>
  );
}
