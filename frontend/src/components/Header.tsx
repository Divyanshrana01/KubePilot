import { useState, type ReactNode } from "react";
import { Moon, Sun } from "lucide-react";
import { Button } from "@/components/ui/button";
import { isNight, setNight } from "@/lib/theme";

// The opening screen already has the name as its headline, so it is left out up here.
export function Header({ children, showName = true }: { children?: ReactNode; showName?: boolean }) {
  const [night, setNightState] = useState(isNight);

  function toggle() {
    setNight(!night);
    setNightState(!night);
  }

  return (
    <header className="flex shrink-0 items-center px-5 py-4 sm:px-8">
      {showName && <p className="wordmark text-xl leading-none">KubePilot</p>}
      <div className="-mr-3 ml-auto flex items-center">
        {children}
        <Button variant="ghost" size="sm" onClick={toggle} aria-label={night ? "Use day colours" : "Use night colours"}>
          {night ? <Sun className="h-[1.15rem] w-[1.15rem]" /> : <Moon className="h-[1.15rem] w-[1.15rem]" />}
        </Button>
      </div>
    </header>
  );
}
