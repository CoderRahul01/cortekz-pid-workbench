import type { Item } from './types'

/** The item's P&ID symbol, so a row looks like what it points to on the drawing. */
export function Symbol({ item }: { item: Pick<Item, 'category' | 'tag' | 'data'> }) {
  const place = item.data.mounting_location ?? ''
  const type = (item.data.valve_type ?? '').toLowerCase()
  const shape = () => {
    switch (item.category) {
      case 'instrument':
        if (item.tag.startsWith('I-')) return <path d="M10 2l8 8-8 8-8-8z" />
        if (place.startsWith('SIS')) return <path d="M2 2h16v16H2zM10 2l8 8-8 8-8-8zM2 10h16" />
        if (place.startsWith('DCS')) return <><path d="M2 2h16v16H2zM2 10h16" /><circle cx="10" cy="10" r="8" /></>
        return <><circle cx="10" cy="10" r="8" strokeDasharray={place && place !== 'Unknown' ? undefined : '3 2.2'} />{place.startsWith('Local') && <path d="M2 9h16M2 11.500h16" />}</>
      case 'line':
        return <path d="M1 10h18M8 6.500l5 3.500-5 3.500z" />
      case 'valve':
        if (type.includes('check')) return <path d="M3 4v12M17 4v12M3 5l14 10" />
        if (type.includes('psv') || type.includes('relief')) return <path d="M10 11l-5 7h10zM10 11l7-5v10zM10 11V2M7.500 4l5 1.500M7.500 7l5 1.500" />
        return <path d={`M2 7v10l16-10v10zM10 12V${type.includes('manual') || !type ? 8 : 5}${type.includes('control') ? 'M6 5a4 4 0 018 0z' : type && !type.includes('manual') ? 'M7 1.500h6V5H7z' : 'M7 8h6'}`} />
      case 'equipment':
        return <path d="M5 5h10c4 0 4 10 0 10H5C1 15 1 5 5 5z" />
      default:
        return <path d="M10 2v9M4 11h12M4 14h12M10 14v4" />
    }
  }
  const color = item.category === 'nozzle' ? 'equipment' : item.category
  return (
    <svg viewBox="0 0 20 20" className="size-5 shrink-0" fill="none" stroke={`var(--color-${color})`} strokeWidth="1.4" strokeLinejoin="round" aria-hidden="true">
      {shape()}
    </svg>
  )
}
