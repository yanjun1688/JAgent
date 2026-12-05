import { ContentSection } from '../components/content-section'
import { AppearanceForm } from './appearance-form'

export function SettingsAppearance() {
  return (
    <ContentSection
      title='外观'
      desc='调整界面外观；亮色/暗色主题即时生效。'
    >
      <AppearanceForm />
    </ContentSection>
  )
}
