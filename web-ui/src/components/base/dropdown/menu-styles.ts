/**
 * Shared visual recipe for BoardUI menu surfaces.
 *
 * Select and Dropdown intentionally keep their distinct React Aria semantics
 * (single-value listbox vs. action menu), while consuming the same panel,
 * motion, and row treatments from here.
 */
export const MENU_POPOVER_SURFACE = [
  "z-[70] max-w-[calc(100vw-32px)] overflow-y-auto",
  "rounded-xl border border-white/[0.16] bg-[#1b1f2a] backdrop-blur-none p-2 shadow-2xl shadow-black/90 ring-1 ring-black/60 text-zinc-100",
  "transition-transform duration-100 ease-out",
  "data-[entering]:scale-[0.98]",
  "data-[exiting]:opacity-0 data-[exiting]:scale-[0.98]",
  "data-[placement=bottom]:origin-top-left data-[placement=top]:origin-bottom-left",
  "data-[placement=left]:origin-right data-[placement=right]:origin-left",
].join(" ");

export const MENU_POPOVER_WIDTH = "min-w-[266px]";

export const MENU_ITEMS_CONTAINER = "flex w-full flex-col gap-1 outline-none";

export const MENU_ITEM = [
  "flex w-full cursor-pointer items-center gap-2 rounded-lg px-2.5 py-2 text-left text-xs font-medium",
  "text-zinc-200 outline-none transition-colors",
].join(" ");

export const MENU_ITEM_ACTIVE = "bg-white/[0.1] text-white";

export const MENU_ITEM_INTERACTIVE =
  "hover:bg-white/[0.08] hover:text-white focus-visible:bg-white/[0.08] focus-visible:text-white";
