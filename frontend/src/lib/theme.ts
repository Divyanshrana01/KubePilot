const KEY = "kubepilot_theme";

export const isNight = () => document.documentElement.classList.contains("dark");

export function setNight(night: boolean) {
  document.documentElement.classList.toggle("dark", night);
  localStorage.setItem(KEY, night ? "night" : "day");
}

// Called before the first render so the saved palette does not flash.
export function restoreTheme() {
  document.documentElement.classList.toggle("dark", localStorage.getItem(KEY) === "night");
}
