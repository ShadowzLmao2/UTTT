package io.github.shadowzlmao2.uttt;

import android.content.Context;
import android.content.Intent;
import android.content.IntentFilter;
import android.os.BatteryManager;
import android.os.Build;
import android.os.PowerManager;
import com.getcapacitor.JSObject;
import com.getcapacitor.Plugin;
import com.getcapacitor.PluginCall;
import com.getcapacitor.PluginMethod;
import com.getcapacitor.annotation.CapacitorPlugin;

// How hot the phone is: level 0 (fine) to 3 (very hot), and the battery's temperature.
@CapacitorPlugin(name = "Thermal")
public class ThermalPlugin extends Plugin {
    @PluginMethod
    public void getState(PluginCall call) {
        JSObject state = new JSObject();
        int level = 0;
        if (Build.VERSION.SDK_INT >= 29) {      // Android's own verdict: 0 none, 1 light, 2 moderate, 3+ severe
            PowerManager power = (PowerManager) getContext().getSystemService(Context.POWER_SERVICE);
            level = Math.min(3, power.getCurrentThermalStatus());
        }
        Intent battery = getContext().registerReceiver(null, new IntentFilter(Intent.ACTION_BATTERY_CHANGED));
        if (battery != null) {
            int tenths = battery.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, -1);
            if (tenths > 0) {
                double celsius = tenths / 10.0;
                state.put("celsius", celsius);
                level = Math.max(level, celsius >= 45 ? 3 : celsius >= 41 ? 2 : celsius >= 38 ? 1 : 0);
            }
        }
        state.put("level", level);
        call.resolve(state);
    }
}
