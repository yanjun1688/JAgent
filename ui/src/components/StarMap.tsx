import { useEffect, useRef } from 'react'
import * as THREE from 'three'
import type { TimelineItem } from '../lib/api'

type Theme = 'dark' | 'light'

interface Palette {
  clear: number
  line: number
  dust: number
  color: Record<string, number>
}

const PALETTE: Record<Theme, Palette> = {
  dark: {
    clear: 0x05050a,
    line: 0x164e63,
    dust: 0x1e3a5f,
    color: { ok: 0x22d3ee, live: 0xf0abfc, bad: 0xef4444, warn: 0xf59e0b, skip: 0x4b5563, pending: 0x374151 },
  },
  light: {
    clear: 0xeef0f8,
    line: 0x93a4c4,
    dust: 0x9aa6bd,
    color: { ok: 0x0e7490, live: 0xbe185d, bad: 0xdc2626, warn: 0xb45309, skip: 0x94a3b8, pending: 0xcbd5e1 },
  },
}

function glowTexture(color: number): THREE.Texture {
  const size = 128
  const canvas = document.createElement('canvas')
  canvas.width = size
  canvas.height = size
  const ctx = canvas.getContext('2d')
  if (ctx) {
    const c = new THREE.Color(color)
    const rgb = `${Math.round(c.r * 255)}, ${Math.round(c.g * 255)}, ${Math.round(c.b * 255)}`
    const gradient = ctx.createRadialGradient(size / 2, size / 2, 0, size / 2, size / 2, size / 2)
    gradient.addColorStop(0, `rgba(${rgb}, 0.9)`)
    gradient.addColorStop(0.35, `rgba(${rgb}, 0.35)`)
    gradient.addColorStop(1, `rgba(${rgb}, 0)`)
    ctx.fillStyle = gradient
    ctx.fillRect(0, 0, size, size)
  }
  const texture = new THREE.CanvasTexture(canvas)
  texture.needsUpdate = true
  return texture
}

interface StarMapProps {
  nodes: TimelineItem[]
  verdict: string
  live: boolean
  selected: number | null
  theme: Theme
  onSelect: (node: TimelineItem) => void
}

/**
 * The run as a constellation in space: one star per timeline node, top to
 * bottom in time order, connected by a faint line. Click a star to read it.
 * The palette follows the page theme — the canvas is opaque, so it must.
 */
export function StarMap({ nodes, live, selected, theme, onSelect }: StarMapProps) {
  const hostRef = useRef<HTMLDivElement | null>(null)
  const latest = useRef({ nodes, onSelect })
  latest.current = { nodes, onSelect }

  useEffect(() => {
    const host = hostRef.current
    if (!host || nodes.length === 0) return
    const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
    const palette = PALETTE[theme]

    const scene = new THREE.Scene()
    const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 400)
    const renderer = new THREE.WebGLRenderer({ antialias: true })
    renderer.setPixelRatio(Math.min(window.devicePixelRatio, 2))
    renderer.setClearColor(palette.clear, 1)
    host.appendChild(renderer.domElement)

    const span = Math.max(nodes.length - 1, 1) * 1.65
    const positions: THREE.Vector3[] = nodes.map((_, index) => {
      const offset = index - (nodes.length - 1) / 2
      return new THREE.Vector3(Math.sin(index * 1.05) * 1.5, -offset * 1.65, Math.cos(index * 0.86) * 0.9)
    })

    const starGeometry = new THREE.BufferGeometry().setFromPoints(positions)
    const colors = new Float32Array(nodes.length * 3)
    nodes.forEach((node, index) => {
      const color = new THREE.Color(palette.color[node.status] ?? palette.color.pending)
      colors.set([color.r, color.g, color.b], index * 3)
    })
    starGeometry.setAttribute('color', new THREE.BufferAttribute(colors, 3))
    const starMaterial = new THREE.PointsMaterial({
      size: 0.34,
      vertexColors: true,
      transparent: true,
      opacity: 0.95,
      depthWrite: false,
      blending: THREE.AdditiveBlending,
      sizeAttenuation: true,
    })
    const stars = new THREE.Points(starGeometry, starMaterial)
    scene.add(stars)

    const lineGeometry = new THREE.BufferGeometry().setFromPoints(positions)
    const lineMaterial = new THREE.LineBasicMaterial({ color: palette.line, transparent: true, opacity: 0.85 })
    scene.add(new THREE.Line(lineGeometry, lineMaterial))

    const dustCount = 320
    const dust = new Float32Array(dustCount * 3)
    for (let i = 0; i < dustCount; i += 1) {
      dust[i * 3] = (Math.random() - 0.5) * 26
      dust[i * 3 + 1] = (Math.random() - 0.5) * (span + 14)
      dust[i * 3 + 2] = -4 - Math.random() * 16
    }
    const dustGeometry = new THREE.BufferGeometry()
    dustGeometry.setAttribute('position', new THREE.BufferAttribute(dust, 3))
    const dustMaterial = new THREE.PointsMaterial({ color: palette.dust, size: 0.06, transparent: true, opacity: 0.75 })
    const dustPoints = new THREE.Points(dustGeometry, dustMaterial)
    scene.add(dustPoints)

    const sprite = new THREE.Sprite(
      new THREE.SpriteMaterial({
        map: glowTexture(palette.color.live),
        transparent: true,
        depthWrite: false,
        blending: THREE.AdditiveBlending,
      }),
    )
    sprite.scale.setScalar(2.6)
    sprite.position.copy(positions[positions.length - 1])
    if (live) scene.add(sprite)

    const ringGeometry = new THREE.RingGeometry(0.34, 0.4, 48)
    const ringMaterial = new THREE.MeshBasicMaterial({
      color: palette.color.ok,
      transparent: true,
      opacity: 0.9,
      side: THREE.DoubleSide,
    })
    const ring = new THREE.Mesh(ringGeometry, ringMaterial)
    if (selected !== null && positions[selected]) {
      ring.position.copy(positions[selected])
      scene.add(ring)
    }

    camera.position.set(0, 0, span * 0.9 + 8.5)
    camera.lookAt(0, 0, 0)

    const resize = () => {
      const width = host.clientWidth || 1
      const height = host.clientHeight || 1
      renderer.setSize(width, height, false)
      camera.aspect = width / height
      camera.updateProjectionMatrix()
    }
    resize()
    const observer = new ResizeObserver(resize)
    observer.observe(host)

    const raycaster = new THREE.Raycaster()
    raycaster.params.Points!.threshold = 0.45
    const pointer = new THREE.Vector2()

    const onPointerDown = (event: PointerEvent) => {
      const rect = renderer.domElement.getBoundingClientRect()
      pointer.x = ((event.clientX - rect.left) / rect.width) * 2 - 1
      pointer.y = -((event.clientY - rect.top) / rect.height) * 2 + 1
      raycaster.setFromCamera(pointer, camera)
      const hit = raycaster.intersectObject(stars)[0]
      if (hit?.index !== undefined) {
        const node = latest.current.nodes[hit.index]
        if (node) latest.current.onSelect(node)
      }
    }
    renderer.domElement.addEventListener('pointerdown', onPointerDown)

    const clock = new THREE.Clock()
    let frame = 0
    const animate = () => {
      const elapsed = clock.getElapsedTime()
      if (!reduced) {
        dustPoints.rotation.z = Math.sin(elapsed * 0.06) * 0.04
        starMaterial.opacity = 0.86 + Math.sin(elapsed * 2.2) * 0.1
        if (live) sprite.scale.setScalar(2.3 + Math.sin(elapsed * 2.6) * 0.5)
      }
      renderer.render(scene, camera)
      frame = requestAnimationFrame(animate)
    }
    animate()

    return () => {
      cancelAnimationFrame(frame)
      observer.disconnect()
      renderer.domElement.removeEventListener('pointerdown', onPointerDown)
      scene.traverse((object) => {
        if (object instanceof THREE.Mesh || object instanceof THREE.Points || object instanceof THREE.Line) {
          object.geometry.dispose()
          const material = object.material
          if (Array.isArray(material)) material.forEach((item) => item.dispose())
          else material.dispose()
        }
        if (object instanceof THREE.Sprite) object.material.map?.dispose()
      })
      renderer.dispose()
      host.removeChild(renderer.domElement)
    }
  }, [nodes, live, selected, theme])

  if (nodes.length === 0) {
    return (
      <div className="flex h-full items-center justify-center px-6 text-center font-mono text-xs text-text-tertiary">
        星图会在任务开始时点亮第一颗星
      </div>
    )
  }

  return <div ref={hostRef} className="h-full w-full" data-testid="star-map" />
}
