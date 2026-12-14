import { MarketingHeader } from '@/components/marketing/MarketingHeader';
import { ScrollController } from '@/components/marketing/ScrollController';
import { HeroSection } from '@/components/marketing/HeroSection';
import { PipelineAndRag } from '@/components/marketing/PipelineAndRag';
import {
  CapabilitiesAndApi,
  MarketingFooter,
} from '@/components/marketing/CapabilitiesAndApi';

export default function MarketingHomePage() {
  return (
    <div id="marketing-view">
      <MarketingHeader />
      <ScrollController />
      <main id="main-content">
        <HeroSection />
        <PipelineAndRag />
        <CapabilitiesAndApi />
      </main>
      <MarketingFooter />
    </div>
  );
}
