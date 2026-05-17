export function CategoryChip({ category }: { category?: string }) {
  if (!category) return null;
  return (
    <span className="inline-flex items-center rounded-full bg-zinc-100 text-zinc-700 px-2 py-0.5 text-[11px] font-medium">
      {category}
    </span>
  );
}
