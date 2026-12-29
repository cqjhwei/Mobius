import 'package:fl_clash/common/mobius_motion.dart';
import 'dart:convert';
import 'dart:io';
import 'package:fl_clash/common/common.dart';
import 'package:fl_clash/database/database.dart';
import 'package:fl_clash/database/migration.dart';
import 'package:fl_clash/views/mobius_palette.dart';
import 'package:fl_clash/enum/enum.dart';
import 'package:fl_clash/models/models.dart';
import 'package:fl_clash/providers/providers.dart';
import 'package:flutter/widgets.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import '../test/helpers/app_paths.dart';
import '../test/helpers/preferences.dart';

void main() {
  TestWidgetsFlutterBinding.ensureInitialized();
  test('preserves a saved Android profile, preferences and backup', () async {
    final base = Directory(Platform.environment['MOBIUS_TEST_HOME']!);
    final home = Directory(base.path + '/files');
    final saved = File(base.path + '/preferences.json');
    final save = File(base.path + '/previous.zip');
    await home.create(recursive: true);
    await useAppPaths(home);
    final dbfile = File(await appPath.databasePath);
    await dbfile.parent.create(recursive: true);
    loadAppLocalizations(const Locale('zh'));
    await mockPreferences(
      saved.existsSync()
          ? Map<String, Object>.from(jsonDecode(await saved.readAsString()))
          : {'version': 1},
    );
    final config = await migration.run();
    final c = ProviderContainer(overrides: buildConfigOverrides(config))
      ..listen(configProvider, (_, __) {});
    addTearDown(() => database.close());
    addTearDown(c.dispose);
    const profile = Profile(
      id: 17,
      type: ProfileType.url,
      label: 'TC 示例订阅',
      url: 'https://example.org/demo.yaml',
      autoUpdateDuration: Duration(hours: 24),
      scriptId: 3,
      currentGroupName: '核心优选',
      selectedMap: {'核心优选': '🇹🇼 台湾', '🇹🇼 台湾': 'TW-02', '🇭🇰 香港': 'HK-05'},
    );
    final file = await profile.file;
    final script = File(await appPath.getScriptPath('3'));
    const profileText = 'proxies: []\nrules: [MATCH,DIRECT]\n';
    const scriptText = 'function main(config) { return config; }';
    Future<void> persist() async {
      expect(await preferences.saveConfig(c.read(configProvider)), isTrue);
      final p = await SharedPreferences.getInstance();
      await saved.writeAsString(
        jsonEncode({for (final k in p.getKeys()) k: p.get(k)}),
      );
    }

    final phase = Platform.environment['PHASE']!;
    if (phase == 'write') {
      expect(dbfile.existsSync(), isFalse);
      await database.customStatement(
        "INSERT INTO scripts (id, label, last_update_time) VALUES (3,'TC 示例 JS',1)",
      );
      await database.profilesDao.putAll([profile.toCompanion(0)]);
      await file.create(recursive: true);
      await script.create(recursive: true);
      await file.writeAsString(profileText);
      await script.writeAsString(scriptText);
      c.read(currentProfileIdProvider.notifier).value = 17;
      c
          .read(appSettingProvider.notifier)
          .update(
            (v) => v.copyWith(
              autoLaunch: false,
              hideIp: true,
              delayTestTimeout: 8000,
              dashboardWidgets: const [
                DashboardWidget.outboundMode,
                DashboardWidget.networkSpeed,
                DashboardWidget.currentOutbound,
              ],
            ),
          );
      c.read(themeSettingProvider.notifier).update(mobiusPalettes[91].apply);
      c
          .read(patchClashConfigProvider.notifier)
          .update((v) => v.copyWith(mixedPort: 7899));
      c
          .read(proxiesStyleSettingProvider.notifier)
          .update(
            (v) => v.copyWith(
              mobiusDelayStyle: MobiusMotion.tide,
              mobiusRetryOnce: true,
              mobiusStars: ['[17,"核心优选","台湾"]'],
              mobiusLooks: ['91:tide'],
              hideTimeoutProxies: true,
              cardType: ProxyCardType.compact,
            ),
          );
      await persist();
      expect(await saved.readAsString(), contains('tcRetryOnce'));
      final a = c.read(backupActionProvider.notifier);
      expect(
        await a.backup((p) async {
          await File(p).copy(save.path);
          return true;
        }),
        true,
      );
      expect(await save.length(), greaterThan(50));
      print(
        'Synthetic SQLite database, shared preferences, profile, script and archived backup saved.',
      );
      return;
    }

    if (phase == 'backup') {
      expect(dbfile.existsSync(), isFalse);
      final a = c.read(backupActionProvider.notifier);
      expect(await a.restore(RestoreOption.all, (_) async => save.path), true);
    }
    expect(await dbfile.exists(), isTrue);
    final row = (await database.profilesDao.query().get()).single;
    expect(row.id, 17);
    expect(row.currentGroupName, profile.currentGroupName);
    expect(row.url, profile.url);
    expect(row.selectedMap, profile.selectedMap);
    expect(row.scriptId, 3);
    expect(await file.readAsString(), profileText);
    expect(await script.readAsString(), scriptText);
    expect(c.read(currentProfileIdProvider), 17);
    expect(c.read(appSettingProvider).autoLaunch, false);
    expect(c.read(appSettingProvider).hideIp, true);
    expect(c.read(appSettingProvider).dashboardWidgets, const [
      DashboardWidget.outboundMode,
      DashboardWidget.networkSpeed,
      DashboardWidget.currentOutbound,
    ]);
    expect(c.read(appSettingProvider).delayTestTimeout, 8000);
    expect(c.read(patchClashConfigProvider).mixedPort, 7899);
    expect(mobiusPalettes[91].matches(c.read(themeSettingProvider)), true);
    final style = c.read(proxiesStyleSettingProvider);
    expect(style.cardType, ProxyCardType.compact);
    expect(style.hideTimeoutProxies, isTrue);
    expect(
      style.mobiusDelayStyle,
      phase == 'relaunch' ? MobiusMotion.heart : MobiusMotion.tide,
    );
    expect(style.mobiusSyncDelay, phase != 'relaunch');
    expect(style.mobiusRetryOnce, phase != 'relaunch');
    expect(style.mobiusStars, ['[17,"核心优选","台湾"]']);
    expect(style.mobiusLooks, ['91:tide']);
    if (phase == 'upgrade') {
      c
          .read(proxiesStyleSettingProvider.notifier)
          .update(
            (v) => v.copyWith(
              mobiusDelayStyle: MobiusMotion.heart,
              mobiusSyncDelay: false,
              mobiusRetryOnce: false,
              mobiusStars: ['[17,"核心优选","台湾"]'],
              mobiusLooks: ['91:tide'],
            ),
          );
      await persist();
    }
    print(
      'Mobius $phase verified. Profile, subscription, group choices TW/HK, JS, #92, timeout, settings, animation: ${style.mobiusDelayStyle}, ${style.mobiusSyncDelay}',
    );
  }, timeout: const Timeout(Duration(seconds: 50)));
}
