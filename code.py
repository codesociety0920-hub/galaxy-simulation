import math
import random
import pygame

# --- Window & Simulation Settings ---
window_width = 1200
window_height = 800
target_fps = 60

# --- Real Astronomical Units (SI) ---
g = 6.6743e-11             # Gravitational constant (m^3 kg^-1 s^-2)
sm = 1.9885e30             # Solar mass (kg)
mpp = 1.5e18               # Meters per pixel (~160 light-years/px)

sim_speed = 9.0e13         # Simulated seconds per real second
substeps = 2               # Velocity Verlet substeps per frame
spiral_rate = 3            # Recompute spiral perturbation every N substeps

# --- Galaxy Mass, Halo & Geometry ---
gmass = 4.5e10 * sm        # Central bulge/core mass (~45 billion solar masses)
eps = 35 * mpp             # Plummer softening radius

halo_v = 220_000.0         # Dark matter halo asymptotic velocity (220 km/s)
halo_r = 110 * mpp         # Dark matter halo core radius

r_d = 110 * mpp            # Exponential disk scale length (R_d)
max_r = 360 * mpp          # Maximum disk radius
disk_z = 6 * mpp           # Vertical disk thickness
bulge_r = 36 * mpp         # Central bulge radial spread
bulge_z = 20 * mpp         # Central bulge vertical spread

# --- 4-Arm Spiral Density Wave ---
arm_count = 4              # 4 distinct trailing spiral arms
arm_twist = 3.6            # Graceful sweep per arm (no ring overlap)
arm_spread = 0.20          # Tight initial arm width
spiral_r0 = 35 * mpp       # Inner reference radius
omega_p = 0.75e-15         # Pattern angular rotation speed (rad/s)
spiral_amp = 6.5e8         # Gentle conservative potential amplitude (m^2/s^2)

# --- Particle Counts ---
disk_count = 2000
bulge_count = 500
dust_count = 280

# --- 3D Orthographic Camera ---
rot = 0.0
tilt = math.radians(38)
zoom = 1.0


def make_glow_sprite(radius, color, intensity=1.0):
    """Pre-renders a smooth radial glow on a black surface for BLEND_RGB_ADD."""
    size = radius * 2
    surf = pygame.Surface((size, size))
    surf.fill((0, 0, 0))
    for r in range(radius, 0, -1):
        t = 1.0 - (r / radius)
        fade = (t ** 2.8) * intensity
        c = (
            min(255, int(color[0] * fade)),
            min(255, int(color[1] * fade)),
            min(255, int(color[2] * fade)),
        )
        pygame.draw.circle(surf, c, (radius, radius), r)
    return surf


def spiral_phase(x, y, t):
    """Returns the 4-arm trailing logarithmic spiral phase (0 mod 2pi on arms)."""
    r = math.hypot(x, y)
    angle = math.atan2(y, x)
    r_safe = max(r, spiral_r0)
    return (
        arm_count * (angle - omega_p * t)
        + arm_twist * math.log(r_safe / spiral_r0)
    )


def spiral_acceleration(p, t):
    """Attractive conservative rotating 4-arm gravitational density wave."""
    r = math.hypot(p.x, p.y)
    if r < 1e-5:
        return pygame.Vector3()

    r_safe = max(r, spiral_r0)
    phase = spiral_phase(p.x, p.y, t)

    # Smooth fade inside the central bulge so the core stays round
    core_fade = 1.0 - math.exp(-((r / (75 * mpp)) ** 3))
    amp = spiral_amp * core_fade * math.exp(-r / (max_r * 1.4))

    sin_p = math.sin(phase)
    radial = -(amp * arm_twist / r_safe) * sin_p
    tangential = -(amp * arm_count / r_safe) * sin_p

    rx = p.x / r
    ry = p.y / r

    return pygame.Vector3(
        radial * rx - tangential * ry,
        radial * ry + tangential * rx,
        0
    )


def gravity_at(p, spiral_a):
    """Plummer-softened core gravity + dark matter halo + spiral perturbation."""
    r2 = p.x * p.x + p.y * p.y + p.z * p.z

    bulge_f = g * gmass / (r2 + eps * eps) ** 1.5
    halo_f = halo_v * halo_v / (r2 + halo_r * halo_r)
    force = bulge_f + halo_f

    return pygame.Vector3(
        -p.x * force + spiral_a.x,
        -p.y * force + spiral_a.y,
        -p.z * force
    )


def orbit_velocity(x, y, variation=0.03):
    """Computes tangential circular orbital velocity perpendicular to position."""
    r2 = x * x + y * y
    if r2 == 0:
        return 0.0, 0.0

    r = math.sqrt(r2)

    bulge_v2 = g * gmass * r2 / (r2 + eps * eps) ** 1.5
    halo_v2 = halo_v * halo_v * r2 / (r2 + halo_r * halo_r)

    velocity = math.sqrt(bulge_v2 + halo_v2)
    velocity *= random.uniform(1 - variation, 1 + variation)

    return -y / r * velocity, x / r * velocity


class Dust:
    def __init__(self, x, y, z, vx, vy, vz, sprite_levels):
        self.position = pygame.Vector3(x, y, z)
        self.velocity = pygame.Vector3(vx, vy, vz)
        self.acceleration = pygame.Vector3()
        self.spiral_acceleration = pygame.Vector3()
        self.sprite_levels = sprite_levels

        self.sx = 0
        self.sy = 0
        self.depth = 0
        self.wave = 1.0

    def move(self, dt):
        self.position += self.velocity * dt + 0.5 * self.acceleration * dt ** 2

    def finish_update(self, acceleration, dt):
        self.velocity += 0.5 * (self.acceleration + acceleration) * dt
        self.acceleration = acceleration

    def project(self, cp, sp, ct, st, sim_time):
        p = self.position
        x1 = p.x * cp - p.y * sp
        y1 = p.x * sp + p.y * cp
        z1 = p.z

        y2 = y1 * ct + z1 * st
        self.depth = -y1 * st + z1 * ct
        self.sx = round(window_width * 0.5 + (x1 / mpp) * zoom)
        self.sy = round(window_height * 0.5 - (y2 / mpp) * zoom)

        phase = spiral_phase(p.x, p.y, sim_time)
        self.wave = 0.5 * (1.0 + math.cos(phase))

    def draw(self, surface):
        if self.wave < 0.35:
            return
        level = min(
            len(self.sprite_levels) - 1,
            int((self.wave - 0.35) / 0.65 * len(self.sprite_levels))
        )
        sprite = self.sprite_levels[level]
        half = sprite.get_width() // 2
        if -half <= self.sx < window_width + half and -half <= self.sy < window_height + half:
            surface.blit(
                sprite,
                (self.sx - half, self.sy - half),
                special_flags=pygame.BLEND_RGB_ADD
            )


class Star:
    def __init__(self, x, y, z, vx, vy, vz, radius, color, is_disk=True):
        self.position = pygame.Vector3(x, y, z)
        self.velocity = pygame.Vector3(vx, vy, vz)
        self.acceleration = pygame.Vector3()
        self.spiral_acceleration = pygame.Vector3()

        self.radius = radius
        self.base_color = color
        self.is_disk = is_disk

        self.sx = 0
        self.sy = 0
        self.depth = 0
        self.wave = 1.0

    def move(self, dt):
        self.position += self.velocity * dt + 0.5 * self.acceleration * dt ** 2

    def finish_update(self, acceleration, dt):
        self.velocity += 0.5 * (self.acceleration + acceleration) * dt
        self.acceleration = acceleration

    def project(self, cp, sp, ct, st, sim_time):
        p = self.position
        x1 = p.x * cp - p.y * sp
        y1 = p.x * sp + p.y * cp
        z1 = p.z

        y2 = y1 * ct + z1 * st
        self.depth = -y1 * st + z1 * ct
        self.sx = round(window_width * 0.5 + (x1 / mpp) * zoom)
        self.sy = round(window_height * 0.5 - (y2 / mpp) * zoom)

        if self.is_disk:
            phase = spiral_phase(p.x, p.y, sim_time)
            self.wave = 0.5 * (1.0 + math.cos(phase))

    def draw(self, surface):
        if not (0 <= self.sx < window_width and 0 <= self.sy < window_height):
            return

        r, g_c, b = self.base_color
        if self.is_disk:
            # Density-wave compression brightens stars inside the 4 spiral arms
            boost = 0.25 + 0.85 * (self.wave ** 1.9)
            arm_blue = 35 * (self.wave ** 2.6)
            color = (
                min(255, int(r * boost)),
                min(255, int(g_c * boost + arm_blue * 0.45)),
                min(255, int(b * boost + arm_blue)),
            )
            radius = 2 if (self.radius == 2 and self.wave > 0.65) else 1
        else:
            color = (r, g_c, b)
            radius = self.radius

        radius = max(1, round(radius * max(0.5, min(1.6, zoom))))
        pygame.draw.circle(surface, color, (self.sx, self.sy), radius)


def disk_radius():
    while True:
        u1 = max(1e-9, random.random())
        u2 = max(1e-9, random.random())
        r = -r_d * (math.log(u1) + math.log(u2))
        if 32 * mpp <= r <= max_r:
            return r


def disk_pos(spread):
    r = disk_radius()
    arm = random.randrange(arm_count)
    base_angle = (2 * math.pi * arm) / arm_count
    spiral_angle = -(arm_twist / arm_count) * math.log(max(r, spiral_r0) / spiral_r0)
    scatter = random.gauss(0, spread)
    angle = base_angle + spiral_angle + scatter

    x = r * math.cos(angle)
    y = r * math.sin(angle)
    z = random.gauss(0, disk_z * math.exp(-r / (max_r * 1.8)))
    return x, y, z


def bulge_pos():
    return (
        random.gauss(0, bulge_r),
        random.gauss(0, bulge_r),
        random.gauss(0, bulge_z)
    )


def star_color(temperature):
    if temperature > 10000:
        return 175, 205, 255
    elif temperature > 7500:
        return 220, 232, 255
    elif temperature > 6000:
        return 255, 248, 235
    elif temperature > 4800:
        return 255, 224, 175
    else:
        return 255, 190, 140


def prepare_particle(particle, sim_time):
    particle.spiral_acceleration = spiral_acceleration(particle.position, sim_time)
    particle.acceleration = gravity_at(
        particle.position,
        particle.spiral_acceleration
    )


def build_galaxy():
    stars = []
    dust = []

    # Subtle premultiplied nebula wisps (3 smooth fade levels per palette)
    palettes = [
        (22, (70, 115, 210), 0.11),
        (28, (90, 130, 215), 0.08),
        (20, (135, 95, 185), 0.09),
    ]
    dust_sprite_sets = [
        [make_glow_sprite(rad, col, peak * f) for f in (0.35, 0.70, 1.0)]
        for rad, col, peak in palettes
    ]

    # 4-arm spiral disk stars
    for _ in range(disk_count):
        x, y, z = disk_pos(arm_spread)
        vx, vy = orbit_velocity(x, y, variation=0.025)
        vz = random.gauss(0, 7_000)

        radius = random.choices([1, 2], weights=[82, 18])[0]
        brightness = random.uniform(0.70, 1.0)
        if random.random() < 0.45:
            temperature = random.randint(7600, 12000)
        else:
            temperature = random.randint(4800, 7600)

        base_color = star_color(temperature)
        color = tuple(int(c * brightness) for c in base_color)

        star = Star(x, y, z, vx, vy, vz, radius, color, is_disk=True)
        prepare_particle(star, 0.0)
        stars.append(star)

    # Central bulge stars (warm golden-orange core)
    for _ in range(bulge_count):
        x, y, z = bulge_pos()
        vx, vy = orbit_velocity(x, y, variation=0.18)
        vz = random.gauss(0, 65_000)

        radius = random.choices([1, 2], weights=[80, 20])[0]
        brightness = random.uniform(0.70, 1.0)
        temperature = random.randint(4200, 6400)

        base_color = star_color(temperature)
        color = tuple(int(c * brightness) for c in base_color)

        star = Star(x, y, z, vx, vy, vz, radius, color, is_disk=False)
        prepare_particle(star, 0.0)
        stars.append(star)

    # Soft glowing nebula clouds along the 4 arms
    for _ in range(dust_count):
        x, y, z = disk_pos(arm_spread * 0.85)
        vx, vy = orbit_velocity(x, y, variation=0.02)
        vz = random.gauss(0, 5_000)

        d = Dust(x, y, z, vx, vy, vz, random.choice(dust_sprite_sets))
        prepare_particle(d, 0.0)
        dust.append(d)

    return stars, dust


def main():
    global rot, tilt, zoom

    pygame.init()
    screen = pygame.display.set_mode((window_width, window_height))
    pygame.display.set_caption("Galaxy Simulation")

    clock = pygame.time.Clock()
    font = pygame.font.Font(None, 26)

    # Smooth additive core glow (premultiplied on black)
    core_glow = make_glow_sprite(110, (255, 195, 130), intensity=0.28)
    core_center = make_glow_sprite(38, (255, 238, 210), intensity=0.38)

    stars, dust = build_galaxy()
    particles = stars + dust

    sim_time = 0.0
    physics_step = 0
    paused = False
    dragging = False
    last_mouse = (0, 0)
    running = True

    while running:
        dt = min(clock.tick(target_fps) / 1000.0, 0.05)
        sdt = dt * sim_speed / substeps

        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN:
                if event.key == pygame.K_SPACE:
                    paused = not paused
                elif event.key == pygame.K_r:
                    rot = 0.0
                    tilt = math.radians(38)
                    zoom = 1.0
            elif event.type == pygame.MOUSEWHEEL:
                zoom = max(0.3, min(4.0, zoom * (1.1 ** event.y)))
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
                dragging = True
                last_mouse = event.pos
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                dragging = False
            elif event.type == pygame.MOUSEMOTION and dragging:
                mx, my = event.pos
                dx = mx - last_mouse[0]
                dy = my - last_mouse[1]
                rot += dx * 0.006
                tilt = max(-math.pi / 2, min(math.pi / 2, tilt + dy * 0.006))
                last_mouse = (mx, my)

        if not paused:
            for _ in range(substeps):
                sim_time += sdt
                physics_step += 1
                update_spiral = physics_step % spiral_rate == 0

                for particle in particles:
                    particle.move(sdt)

                for particle in particles:
                    if update_spiral:
                        particle.spiral_acceleration = spiral_acceleration(
                            particle.position,
                            sim_time
                        )

                    acceleration = gravity_at(
                        particle.position,
                        particle.spiral_acceleration
                    )
                    particle.finish_update(acceleration, sdt)

        cp, sp = math.cos(rot), math.sin(rot)
        ct, st = math.cos(tilt), math.sin(tilt)

        for particle in particles:
            particle.project(cp, sp, ct, st, sim_time)

        stars.sort(key=lambda s: s.depth)

        screen.fill((2, 3, 9))

        # Soft nebula mist and galactic core glow
        for d in dust:
            d.draw(screen)

        cx, cy = window_width // 2, window_height // 2
        g_half = core_glow.get_width() // 2
        c_half = core_center.get_width() // 2
        screen.blit(core_glow, (cx - g_half, cy - g_half), special_flags=pygame.BLEND_RGB_ADD)
        screen.blit(core_center, (cx - c_half, cy - c_half), special_flags=pygame.BLEND_RGB_ADD)

        # Depth-sorted crisp stars
        for s in stars:
            s.draw(screen)

        fps_text = font.render(
            f"FPS: {clock.get_fps():.0f} | Zoom: {zoom:.1f}x | Drag: Rotate | Scroll: Zoom | Space: Pause | R: Reset",
            True,
            (225, 230, 245)
        )
        screen.blit(fps_text, (15, 15))
        pygame.display.flip()

    pygame.quit()


if __name__ == "__main__":
    main()