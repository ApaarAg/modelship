import { GlassProvider } from "@/components/glassyui/glass-provider";
import Hero32 from "@/components/originkit/hero-32";

export default function App() {
  return (
    <GlassProvider defaultTheme="dark">
      <Hero32 />
    </GlassProvider>
  );
}
