import { useState, type ReactNode } from "react";
import { Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isNight, setNight } from "@/lib/theme";

export function Header({ children }: { children?: ReactNode }) {
  const [night, setNightState] = useState(isNight);

  function toggle() {
    setNight(!night);
    setNightState(!night);
  }

  return (
    <header className="flex shrink-0 items-center justify-between px-4 py-3 sm:px-6">
      <p className="font-display text-2xl font-bold leading-none">KubePilot</p>
      <div className="flex items-center gap-1">
        <Button variant="ghost" size="sm" onClick={toggle}>
          {night ? <Sun className="h-4 w-4" /> : <Moon className="h-4 w-4" />}
          {night ? "Day" : "Night"}
        </Button>
        {children}
      </div>
    </header>
  );
}
