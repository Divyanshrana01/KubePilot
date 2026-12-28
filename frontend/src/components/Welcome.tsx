import { forwardRef, useEffect, useState, type ReactNode } from "react";
import { cn } from "@/lib/utils";
import { Header } from "./Header";

// The name stretches on the first load only, not again after signing in.
let hasStretched = false;

interface WelcomeProps {
  actions?: ReactNode;
  children: ReactNode;
}

// The opening screen, shared by sign in and the first question.
export const Welcome = forwardRef<HTMLDivElement, WelcomeProps>(({ actions, children }, ref) => {
  const [wide, setWide] = useState(hasStretched);

  useEffect(() => {
    // stretching a fallback font would do nothing, so wait for the real one
    void document.fonts.load('800 1em "Mona Sans Variable"').finally(() => {
      hasStretched = true;
      setWide(true);
    });
  }, []);

  return (
    <div ref={ref} className="absolute inset-0 z-20 overflow-y-auto bg-background">
      <div className="flex min-h-full flex-col">
        <Header showName={false}>{actions}</Header>
        <main className="m-auto w-full max-w-4xl px-5 pb-16 pt-6 sm:px-8">
          <h1 className={cn("headline", wide && "wide")}>KubePilot</h1>
          <p className="mb-9 mt-5 max-w-[34rem] text-lg leading-snug text-muted-foreground sm:text-xl sm:leading-snug">
            Ask about Kubernetes or your team&rsquo;s incidents, and check every answer against its source.
          </p>
          {children}
        </main>
      </div>
    </div>
  );
});
Welcome.displayName = "Welcome";
