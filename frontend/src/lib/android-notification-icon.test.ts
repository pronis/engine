import { describe, expect, it } from 'vitest';
import { ANDROID_ACCENT, ANDROID_LARGE_ICON, ANDROID_SMALL_ICON } from './answer-notify';

const sources = Object.entries(
  import.meta.glob<string>('../../src-tauri-android/gen/android/app/src/main/java/com/openjarvis/staff/*.kt', {
    query: '?raw',
    import: 'default',
    eager: true,
  }),
).map(([path, text]) => ({ f: path.split('/').pop()!, text }));
const drawable = Object.values(
  import.meta.glob<string>('../../src-tauri-android/gen/android/app/src/main/res/drawable/ic_stat_pronis.xml', {
    query: '?raw',
    import: 'default',
    eager: true,
  }),
)[0];
const face = Object.keys(
  import.meta.glob('../../src-tauri-android/gen/android/app/src/main/res/drawable-nodpi/ic_face_large.png', { query: '?url', eager: true }),
);
const colors = Object.values(
  import.meta.glob<string>('../../src-tauri-android/gen/android/app/src/main/res/values/colors.xml', {
    query: '?raw',
    import: 'default',
    eager: true,
  }),
)[0];

// Android keeps only the alpha of a status-bar icon, so the launcher icon becomes a solid blob.
describe('Android notification small icon', () => {
  it('every notification the app builds starts from the one helper that sets the glyph', () => {
    expect(sources.length).toBeGreaterThan(0);
    const builders = sources.flatMap(({ f, text }) =>
      [...text.matchAll(/\bNotification(?:Compat)?\.Builder\(/g)].map(() => f),
    );
    expect(builders).toEqual(['KeepAliveService.kt']);
    const service = sources.find((s) => s.f === 'KeepAliveService.kt')!.text;
    expect(service).toMatch(/\.setSmallIcon\(R\.drawable\.ic_stat_pronis\)/);
    expect(service).toMatch(/\.setColor\(ContextCompat\.getColor\(this, R\.color\.pronis_accent\)\)/);
    expect(service).toMatch(/\.setLargeIcon\(BitmapFactory\.decodeResource\(resources, R\.drawable\.ic_face_large\)\)/);
    // call sites only: the `private fun notice(` definition is not one
    expect(service.match(/(?<!fun )\bnotice\(/g)!.length).toBe(5);
    expect(sources.some(({ text }) => text.includes('applicationInfo.icon'))).toBe(false);
  });

  it('the full-colour face the notifications show beside the text ships as a drawable', () => {
    expect(face).toHaveLength(1);
    expect(ANDROID_LARGE_ICON).toBe('ic_face_large');
  });

  it('the glyph is white on transparent only', () => {
    const colours = [...drawable.matchAll(/(?:fillColor|strokeColor)="([^"]+)"/g)].map((m) => m[1].toUpperCase());
    expect(drawable).toBeTruthy();
    expect(colours.length).toBeGreaterThan(0);
    for (const c of colours) expect(c).toBe('#FFFFFF');
    expect(drawable).not.toMatch(/gradient|<bitmap|@mipmap/);
  });

  it('the accent in Kotlin and in the notifications the page sends is one colour', () => {
    const accent = colors.match(/name="pronis_accent">#FF([0-9A-F]{6})</i)![1];
    expect(`#${accent}`.toUpperCase()).toBe(ANDROID_ACCENT);
  });
});
