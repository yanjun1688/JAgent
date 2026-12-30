import { useState, type FormEvent } from 'react'
import { ChevronDown } from 'lucide-react'
import { toast } from 'sonner'
import { fonts } from '@/config/fonts'

type Font = (typeof fonts)[number]
import { cn } from '@/lib/utils'
import { useFont } from '@/context/font-provider'
import { useTheme } from '@/context/theme-provider'
import { Button, buttonVariants } from '@/components/ui/button'
import { Label } from '@/components/ui/label'
import { RadioGroup, RadioGroupItem } from '@/components/ui/radio-group'

export function AppearanceForm() {
  const { font, setFont } = useFont()
  const { theme, resolvedTheme, setTheme } = useTheme()
  const [selectedFont, setSelectedFont] = useState<Font>(font)
  const [selectedTheme, setSelectedTheme] = useState<'light' | 'dark'>(
    resolvedTheme
  )

  function onSubmit(event: FormEvent) {
    event.preventDefault()
    if (selectedFont !== font) setFont(selectedFont)
    if (selectedTheme !== theme) setTheme(selectedTheme)
    toast.success('外观偏好已保存')
  }

  return (
    <form onSubmit={onSubmit} className='space-y-8'>
      <div className='space-y-2'>
        <Label htmlFor='appearance-font'>字体</Label>
        <div className='relative w-max'>
          <select
            id='appearance-font'
            value={selectedFont}
            onChange={(e) => setSelectedFont(e.target.value as Font)}
            className={cn(
              buttonVariants({ variant: 'outline' }),
              'w-50 appearance-none font-normal capitalize',
              'dark:bg-background dark:hover:bg-background'
            )}
          >
            {fonts.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>
          <ChevronDown className='pointer-events-none absolute inset-e-3 top-2.5 h-4 w-4 opacity-50' />
        </div>
        <p className='font-manrope text-[0.8rem] text-muted-foreground'>
          界面使用的字体。
        </p>
      </div>

      <div className='space-y-2'>
        <Label>主题</Label>
        <p className='text-[0.8rem] text-muted-foreground'>选择亮色或暗色。</p>
        <RadioGroup
          onValueChange={(v) => setSelectedTheme(v as 'light' | 'dark')}
          value={selectedTheme}
          className='grid max-w-md grid-cols-2 gap-8 pt-2'
        >
          <label className='cursor-pointer [&:has([data-state=checked])>div]:border-primary'>
            <RadioGroupItem value='light' className='sr-only' />
            <div className='items-center rounded-md border-2 border-muted p-1 hover:border-accent'>
              <div className='space-y-2 rounded-sm bg-[#ecedef] p-2'>
                <div className='space-y-2 rounded-md bg-white p-2 shadow-xs'>
                  <div className='h-2 w-20 rounded-lg bg-[#ecedef]' />
                  <div className='h-2 w-25 rounded-lg bg-[#ecedef]' />
                </div>
                <div className='flex items-center space-x-2 rounded-md bg-white p-2 shadow-xs'>
                  <div className='h-4 w-4 rounded-full bg-[#ecedef]' />
                  <div className='h-2 w-25 rounded-lg bg-[#ecedef]' />
                </div>
                <div className='flex items-center space-x-2 rounded-md bg-white p-2 shadow-xs'>
                  <div className='h-4 w-4 rounded-full bg-[#ecedef]' />
                  <div className='h-2 w-25 rounded-lg bg-[#ecedef]' />
                </div>
              </div>
            </div>
            <span className='block w-full p-2 text-center text-sm font-normal'>
              亮色
            </span>
          </label>

          <label className='cursor-pointer [&:has([data-state=checked])>div]:border-primary'>
            <RadioGroupItem value='dark' className='sr-only' />
            <div className='items-center rounded-md border-2 border-muted bg-popover p-1 hover:bg-accent hover:text-accent-foreground'>
              <div className='space-y-2 rounded-sm bg-slate-950 p-2'>
                <div className='space-y-2 rounded-md bg-slate-800 p-2 shadow-xs'>
                  <div className='h-2 w-20 rounded-lg bg-slate-400' />
                  <div className='h-2 w-25 rounded-lg bg-slate-400' />
                </div>
                <div className='flex items-center space-x-2 rounded-md bg-slate-800 p-2 shadow-xs'>
                  <div className='h-4 w-4 rounded-full bg-slate-400' />
                  <div className='h-2 w-25 rounded-lg bg-slate-400' />
                </div>
                <div className='flex items-center space-x-2 rounded-md bg-slate-800 p-2 shadow-xs'>
                  <div className='h-4 w-4 rounded-full bg-slate-400' />
                  <div className='h-2 w-25 rounded-lg bg-slate-400' />
                </div>
              </div>
            </div>
            <span className='block w-full p-2 text-center text-sm font-normal'>
              暗色
            </span>
          </label>
        </RadioGroup>
      </div>

      <Button type='submit'>保存偏好</Button>
    </form>
  )
}
