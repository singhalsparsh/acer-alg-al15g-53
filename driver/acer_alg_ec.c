// SPDX-License-Identifier: GPL-2.0-only
/*
 * Acer ALG AL15G-53 (Clevo CLV0001) ACPI DCHU Platform Driver
 *
 * Exposes safe sysfs & hwmon interfaces for fan control, temperatures,
 * keyboard RGB/backlight, performance profiles, and FlexiCharger battery limits.
 */

#include <linux/acpi.h>
#include <linux/hwmon.h>
#include <linux/init.h>
#include <linux/kernel.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/slab.h>
#include <linux/sysfs.h>

#define DRIVER_NAME "acer_alg_ec"
#define DCHU_DSM_UUID_STR "93f224e4-fbdc-4bbf-add6-db71bdc0afad"

/* GCMD (Read) command IDs from DSDT */
#define CMD_GET_CAM_STAT      0x05
#define CMD_GET_TP_STAT       0x06
#define CMD_GET_BT_STAT       0x09
#define CMD_GET_FAN_RPM_2     0x63
#define CMD_GET_FAN1_INFO     0x64
#define CMD_GET_FAN2_INFO     0x6E
#define CMD_GET_FAN3_INFO     0x6F
#define CMD_GET_FAN12_RPM     0x70
#define CMD_GET_FAN3_RPM      0x71
#define CMD_GET_FLEXICHARGER  0x77
#define CMD_GET_FEATURES      0x7A

/* SCMD (Write) command IDs from DSDT */
#define CMD_SET_AIRPLANE      0x1F
#define CMD_SET_CAMERA        0x20
#define CMD_SET_BLUETOOTH     0x21
#define CMD_SET_TOUCHPAD      0x22
#define CMD_SET_KBD_LED       0x67
#define CMD_SET_FAN_DUTY      0x68
#define CMD_SET_FAN_AUTO      0x69
#define CMD_SET_FLEXICHARGER  0x76
#define CMD_SET_POWER_MODE    0x79

struct acer_alg_data {
	acpi_handle handle;
	struct device *dev;
	struct device *hwmon_dev;
	struct mutex lock;
	guid_t dsm_guid;

	/* Cached state for sysfs readback */
	u8 fan_auto;
	u8 cpu_duty_pct;
	u8 gpu_duty_pct;
	u8 kbd_r, kbd_g, kbd_b;
	u8 kbd_brightness; /* 0..100 */
	u8 kbd_power;      /* 0 or 1 */
	u8 kbd_mode;
	u8 power_mode;     /* 0=balanced, 1=performance, 2=quiet, 5=powersave */
	u32 raw_cmd;
};

static struct acer_alg_data *g_alg;

static int dchu_eval(struct acer_alg_data *data, u64 cmd, u32 arg, u64 *out)
{
	union acpi_object pkg_elem;
	union acpi_object *res;
	u8 *buf;
	int ret = 0;

	buf = kzalloc(256, GFP_KERNEL);
	if (!buf)
		return -ENOMEM;

	buf[0] = arg & 0xFF;
	buf[1] = (arg >> 8) & 0xFF;
	buf[2] = (arg >> 16) & 0xFF;
	buf[3] = (arg >> 24) & 0xFF;

	pkg_elem.type = ACPI_TYPE_BUFFER;
	pkg_elem.buffer.length = 256;
	pkg_elem.buffer.pointer = buf;

	/* acpi_evaluate_dsm wraps argv4 in a Package if we pass a single element,
	 * wait: acpi_evaluate_dsm expects argv4 to be a Package! Let's pass a
	 * Package containing pkg_elem so Arg3[0] is the 256-byte Buffer.
	 */
	{
		union acpi_object argv4;

		argv4.type = ACPI_TYPE_PACKAGE;
		argv4.package.count = 1;
		argv4.package.elements = &pkg_elem;

		mutex_lock(&data->lock);
		res = acpi_evaluate_dsm(data->handle, &data->dsm_guid, 0, cmd, &argv4);
		mutex_unlock(&data->lock);
	}

	kfree(buf);

	if (!res)
		return -EIO;

	if (res->type == ACPI_TYPE_INTEGER) {
		if (out)
			*out = res->integer.value;
	} else if (res->type == ACPI_TYPE_BUFFER && res->buffer.length >= 4) {
		u64 val = 0;
		int i;
		int n = min_t(int, res->buffer.length, 8);
		for (i = 0; i < n; i++)
			val |= ((u64)res->buffer.pointer[i]) << (i * 8);
		if (out)
			*out = val;
	} else {
		ret = -EPROTO;
	}

	ACPI_FREE(res);
	return ret;
}

/* Convert raw Clevo EC tachometer count to RPM */
static int raw_to_rpm(u16 raw)
{
	if (raw == 0 || raw == 0xFFFF)
		return 0;
	/* Standard Clevo EC formula: 2156250 / raw */
	return 2156250 / raw;
}

/* ---- Sysfs Attributes ---- */

static ssize_t telemetry_show(struct device *dev,
			      struct device_attribute *attr, char *buf)
{
	u64 f1 = 0, f2 = 0, rpm12 = 0;
	int cpu_temp, gpu_temp, cpu_duty, gpu_duty, cpu_rpm, gpu_rpm;
	int ret;

	ret = dchu_eval(g_alg, CMD_GET_FAN1_INFO, 0, &f1);
	if (ret)
		return ret;
	ret = dchu_eval(g_alg, CMD_GET_FAN2_INFO, 0, &f2);
	if (ret)
		return ret;
	ret = dchu_eval(g_alg, CMD_GET_FAN12_RPM, 0, &rpm12);
	if (ret)
		return ret;

	/* f1: (temp1 << 16) | (temp2 << 8) | duty */
	cpu_temp = (f1 >> 16) & 0xFF;
	cpu_duty = ((f1 & 0xFF) * 100 + 127) / 255;

	gpu_temp = (f2 >> 16) & 0xFF;
	gpu_duty = ((f2 & 0xFF) * 100 + 127) / 255;

	cpu_rpm = raw_to_rpm(rpm12 & 0xFFFF);
	gpu_rpm = raw_to_rpm((rpm12 >> 16) & 0xFFFF);

	return sysfs_emit(buf,
			  "cpu_temp=%d\ngpu_temp=%d\ncpu_duty=%d\ngpu_duty=%d\ncpu_rpm=%d\ngpu_rpm=%d\nraw_f1=0x%06llx\nraw_f2=0x%06llx\nraw_rpm=0x%08llx\n",
			  cpu_temp, gpu_temp, cpu_duty, gpu_duty, cpu_rpm, gpu_rpm,
			  f1, f2, rpm12);
}
static DEVICE_ATTR_RO(telemetry);

static ssize_t features_show(struct device *dev,
			     struct device_attribute *attr, char *buf)
{
	u64 val = 0;
	int ret = dchu_eval(g_alg, CMD_GET_FEATURES, 0, &val);
	if (ret)
		return ret;
	return sysfs_emit(buf, "0x%08llx\n", val);
}
static DEVICE_ATTR_RO(features);

static ssize_t fan_auto_show(struct device *dev,
			     struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", g_alg->fan_auto);
}

static ssize_t fan_auto_store(struct device *dev,
			      struct device_attribute *attr,
			      const char *buf, size_t count)
{
	unsigned int val;
	int ret;

	if (kstrtouint(buf, 0, &val))
		return -EINVAL;

	if (val) {
		ret = dchu_eval(g_alg, CMD_SET_FAN_AUTO, 0x0F, NULL);
		if (ret)
			return ret;
		g_alg->fan_auto = 1;
	}
	return count;
}
static DEVICE_ATTR_RW(fan_auto);

static ssize_t fan_duty_show(struct device *dev,
			     struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u %u\n", g_alg->cpu_duty_pct, g_alg->gpu_duty_pct);
}

static ssize_t fan_duty_store(struct device *dev,
			      struct device_attribute *attr,
			      const char *buf, size_t count)
{
	unsigned int cpu_pct, gpu_pct;
	u8 cpu_raw, gpu_raw;
	u32 arg;
	int ret;

	if (sscanf(buf, "%u %u", &cpu_pct, &gpu_pct) != 2)
		return -EINVAL;

	cpu_pct = clamp_val(cpu_pct, 0U, 100U);
	gpu_pct = clamp_val(gpu_pct, 0U, 100U);

	cpu_raw = (cpu_pct * 255) / 100;
	gpu_raw = (gpu_pct * 255) / 100;

	arg = ((u32)gpu_raw << 8) | (u32)cpu_raw;
	ret = dchu_eval(g_alg, CMD_SET_FAN_DUTY, arg, NULL);
	if (ret)
		return ret;

	g_alg->fan_auto = 0;
	g_alg->cpu_duty_pct = cpu_pct;
	g_alg->gpu_duty_pct = gpu_pct;
	return count;
}
static DEVICE_ATTR_RW(fan_duty);

static ssize_t kbd_color_show(struct device *dev,
			      struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u %u %u\n", g_alg->kbd_r, g_alg->kbd_g, g_alg->kbd_b);
}

static ssize_t kbd_color_store(struct device *dev,
			       struct device_attribute *attr,
			       const char *buf, size_t count)
{
	unsigned int r, g, b;
	u32 rgb_arg;
	int ret;

	if (sscanf(buf, "%u %u %u", &r, &g, &b) != 3)
		return -EINVAL;

	r = clamp_val(r, 0U, 255U);
	g = clamp_val(g, 0U, 255U);
	b = clamp_val(b, 0U, 255U);

	/* Ensure backlight is powered on when setting a non-zero color */
	if (r || g || b) {
		if (!g_alg->kbd_power) {
			dchu_eval(g_alg, CMD_SET_KBD_LED, 0x40010000U, NULL);
			g_alg->kbd_power = 1;
		}
	}

	/*
	 * DSDT SCMD 0x67 0xCA RGB path (Local7 = 0x0F):
	 * Local1 (byte 4) = (ARGS >> 16) & 0xFF = R
	 * Local2 (byte 5) = (ARGS >> 8)  & 0xFF = G
	 * Local3 (byte 6) = ARGS & 0xFF         = B
	 * Set zones 0..3 (0xCA 0x03/0x04/0x05/0x07) and zone 6 (0xCA 0x09/0x0A)
	 */
	rgb_arg = ((u32)r << 16) | ((u32)g << 8) | (u32)b;
	ret = dchu_eval(g_alg, CMD_SET_KBD_LED, 0xF0000000U | rgb_arg, NULL);
	if (ret)
		return ret;
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0xF1000000U | rgb_arg, NULL);
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0xF2000000U | rgb_arg, NULL);
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0xF3000000U | rgb_arg, NULL);
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0xF6000000U | rgb_arg, NULL);

	/* Also send legacy C4 single/3-channel RGB path (Local7 = 1, 2, 3) */
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0x10000000U | ((u32)g << 16), NULL);
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0x20000000U | ((u32)r << 16), NULL);
	dchu_eval(g_alg, CMD_SET_KBD_LED, 0x30000000U | ((u32)b << 16), NULL);

	g_alg->kbd_r = r;
	g_alg->kbd_g = g;
	g_alg->kbd_b = b;
	return count;
}
static DEVICE_ATTR_RW(kbd_color);

static ssize_t kbd_zone_store(struct device *dev,
			      struct device_attribute *attr,
			      const char *buf, size_t count)
{
	unsigned int zone, r, g, b;
	u32 arg;
	int ret;

	if (sscanf(buf, "%u %u %u %u", &zone, &r, &g, &b) != 4)
		return -EINVAL;
	if (zone > 3 && zone != 6)
		return -EINVAL;

	r = clamp_val(r, 0U, 255U);
	g = clamp_val(g, 0U, 255U);
	b = clamp_val(b, 0U, 255U);

	arg = (0xFU << 28) | ((u32)zone << 24) | ((u32)r << 16) | ((u32)g << 8) | (u32)b;
	ret = dchu_eval(g_alg, CMD_SET_KBD_LED, arg, NULL);
	return ret ? ret : count;
}
static DEVICE_ATTR_WO(kbd_zone);

static ssize_t kbd_brightness_show(struct device *dev,
				   struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", g_alg->kbd_brightness);
}

static ssize_t kbd_brightness_store(struct device *dev,
				    struct device_attribute *attr,
				    const char *buf, size_t count)
{
	unsigned int pct;
	u32 lvl, arg_c4, arg_ca;
	int ret;

	if (kstrtouint(buf, 0, &pct))
		return -EINVAL;

	pct = clamp_val(pct, 0U, 100U);

	/* C4 brightness path: Local7 = 0x0D, Local2 = (ARGS >> 12) & 0x0F (0..9, 0=max, 9=min) */
	if (pct == 0) {
		ret = dchu_eval(g_alg, CMD_SET_KBD_LED, 0x40000000U, NULL);
		if (ret)
			return ret;
		g_alg->kbd_power = 0;
		g_alg->kbd_brightness = 0;
		return count;
	}

	if (!g_alg->kbd_power) {
		dchu_eval(g_alg, CMD_SET_KBD_LED, 0x40010000U, NULL);
		g_alg->kbd_power = 1;
	}

	/* Map 1..100 -> 9..0 for 0xC4 path */
	lvl = 9 - ((pct * 9) / 100);
	arg_c4 = 0xD0000000U | (lvl << 12);
	ret = dchu_eval(g_alg, CMD_SET_KBD_LED, arg_c4, NULL);
	if (ret)
		return ret;

	/* Also send 0xCA brightness path: Local7 = 0x0F, Local4 = 0x04, val = 0..255 */
	arg_ca = 0xF4000000U | ((pct * 255) / 100);
	dchu_eval(g_alg, CMD_SET_KBD_LED, arg_ca, NULL);

	g_alg->kbd_brightness = pct;
	return count;
}
static DEVICE_ATTR_RW(kbd_brightness);

static ssize_t kbd_effect_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", g_alg->kbd_mode);
}

static ssize_t kbd_effect_store(struct device *dev,
				struct device_attribute *attr,
				const char *buf, size_t count)
{
	unsigned int mode;
	u32 arg;
	int ret;

	if (kstrtouint(buf, 0, &mode))
		return -EINVAL;

	/* Built-in C4 effects: 7..11 (0x07..0x0B) */
	if (mode < 7 || mode > 11)
		return -EINVAL;

	arg = (u32)mode << 28;
	ret = dchu_eval(g_alg, CMD_SET_KBD_LED, arg, NULL);
	if (ret)
		return ret;

	g_alg->kbd_mode = mode;
	return count;
}
static DEVICE_ATTR_RW(kbd_effect);

static ssize_t power_mode_show(struct device *dev,
			       struct device_attribute *attr, char *buf)
{
	return sysfs_emit(buf, "%u\n", g_alg->power_mode);
}

static ssize_t power_mode_store(struct device *dev,
				struct device_attribute *attr,
				const char *buf, size_t count)
{
	unsigned int mode;
	u32 arg;
	int ret;

	if (kstrtouint(buf, 0, &mode))
		return -EINVAL;

	/* Valid DSDT modes for 0x79 Local1=1: 0, 1, 2, 5, 6, 7, 8 */
	if (mode != 0 && mode != 1 && mode != 2 &&
	    mode != 5 && mode != 6 && mode != 7 && mode != 8)
		return -EINVAL;

	arg = 0x01000000U | mode;
	ret = dchu_eval(g_alg, CMD_SET_POWER_MODE, arg, NULL);
	if (ret)
		return ret;

	g_alg->power_mode = mode;
	return count;
}
static DEVICE_ATTR_RW(power_mode);

static ssize_t battery_limit_show(struct device *dev,
				  struct device_attribute *attr, char *buf)
{
	u64 val = 0;
	int ret = dchu_eval(g_alg, CMD_GET_FLEXICHARGER, 0, &val);
	if (ret)
		return ret;

	/* (BAEE >> 1) | (BSCP << 8) | (BTCP << 16) */
	return sysfs_emit(buf, "%llu %llu %llu\n",
			  val & 0xFF, (val >> 8) & 0xFF, (val >> 16) & 0xFF);
}

static ssize_t battery_limit_store(struct device *dev,
				   struct device_attribute *attr,
				   const char *buf, size_t count)
{
	unsigned int en, start, stop;
	int ret;

	if (sscanf(buf, "%u %u %u", &en, &start, &stop) != 3)
		return -EINVAL;

	en = en ? 1 : 0;
	start = clamp_val(start, 40U, 95U);
	stop = clamp_val(stop, start + 5U, 100U);

	/* Subcmd 6: set thresholds (stop << 8 | start) */
	ret = dchu_eval(g_alg, CMD_SET_FLEXICHARGER,
			0x06000000U | (stop << 8) | start, NULL);
	if (ret)
		return ret;

	/* Subcmd 5: enable/disable */
	ret = dchu_eval(g_alg, CMD_SET_FLEXICHARGER, 0x05000000U | en, NULL);
	if (ret)
		return ret;

	/* Subcmd 7: apply */
	ret = dchu_eval(g_alg, CMD_SET_FLEXICHARGER, 0x07000000U | en, NULL);
	return ret ? ret : count;
}
static DEVICE_ATTR_RW(battery_limit);

static ssize_t hw_toggle_store(struct device *dev,
			       struct device_attribute *attr,
			       const char *buf, size_t count)
{
	char name[16];
	unsigned int val;
	u64 cmd;
	int ret;

	if (sscanf(buf, "%15s %u", name, &val) != 2)
		return -EINVAL;

	if (!strcmp(name, "camera"))
		cmd = CMD_SET_CAMERA;
	else if (!strcmp(name, "touchpad"))
		cmd = CMD_SET_TOUCHPAD;
	else if (!strcmp(name, "bluetooth"))
		cmd = CMD_SET_BLUETOOTH;
	else if (!strcmp(name, "airplane"))
		cmd = CMD_SET_AIRPLANE;
	else if (!strcmp(name, "winkey"))
		return dchu_eval(g_alg, CMD_SET_POWER_MODE,
				 0x05000000U | (val ? 1U : 0U), NULL) ?: count;
	else
		return -EINVAL;

	ret = dchu_eval(g_alg, cmd, val ? 1U : 0U, NULL);
	return ret ? ret : count;
}
static DEVICE_ATTR_WO(hw_toggle);

static ssize_t hw_status_show(struct device *dev,
			      struct device_attribute *attr, char *buf)
{
	u64 cam = 0, tp = 0, bt = 0;

	dchu_eval(g_alg, CMD_GET_CAM_STAT, 0, &cam);
	dchu_eval(g_alg, CMD_GET_TP_STAT, 0, &tp);
	dchu_eval(g_alg, CMD_GET_BT_STAT, 0, &bt);

	return sysfs_emit(buf, "camera=%llu\ntouchpad=%llu\nbluetooth=%llu\n",
			  cam, tp, bt);
}
static DEVICE_ATTR_RO(hw_status);

static struct attribute *acer_alg_attrs[] = {
	&dev_attr_telemetry.attr,
	&dev_attr_features.attr,
	&dev_attr_fan_auto.attr,
	&dev_attr_fan_duty.attr,
	&dev_attr_kbd_color.attr,
	&dev_attr_kbd_zone.attr,
	&dev_attr_kbd_brightness.attr,
	&dev_attr_kbd_effect.attr,
	&dev_attr_power_mode.attr,
	&dev_attr_battery_limit.attr,
	&dev_attr_hw_toggle.attr,
	&dev_attr_hw_status.attr,
	NULL,
};
ATTRIBUTE_GROUPS(acer_alg);

/* ---- Hwmon interface ---- */

static umode_t acer_hwmon_is_visible(const void *drvdata,
				     enum hwmon_sensor_types type,
				     u32 attr, int channel)
{
	if (type == hwmon_temp && attr == hwmon_temp_input && channel < 2)
		return 0444;
	if (type == hwmon_fan && attr == hwmon_fan_input && channel < 2)
		return 0444;
	return 0;
}

static int acer_hwmon_read(struct device *dev, enum hwmon_sensor_types type,
			   u32 attr, int channel, long *val)
{
	u64 res = 0;
	int ret;

	if (type == hwmon_temp && attr == hwmon_temp_input) {
		ret = dchu_eval(g_alg, channel == 0 ? CMD_GET_FAN1_INFO : CMD_GET_FAN2_INFO,
				0, &res);
		if (ret)
			return ret;
		*val = ((res >> 16) & 0xFF) * 1000L;
		return 0;
	}

	if (type == hwmon_fan && attr == hwmon_fan_input) {
		ret = dchu_eval(g_alg, CMD_GET_FAN12_RPM, 0, &res);
		if (ret)
			return ret;
		*val = raw_to_rpm(channel == 0 ? (res & 0xFFFF) : ((res >> 16) & 0xFFFF));
		return 0;
	}

	return -EOPNOTSUPP;
}

static const struct hwmon_ops acer_hwmon_ops = {
	.is_visible = acer_hwmon_is_visible,
	.read = acer_hwmon_read,
};

static const struct hwmon_channel_info * const acer_hwmon_info[] = {
	HWMON_CHANNEL_INFO(temp, HWMON_T_INPUT, HWMON_T_INPUT),
	HWMON_CHANNEL_INFO(fan, HWMON_F_INPUT, HWMON_F_INPUT),
	NULL
};

static const struct hwmon_chip_info acer_hwmon_chip_info = {
	.ops = &acer_hwmon_ops,
	.info = acer_hwmon_info,
};

/* ---- Platform / ACPI Driver ---- */

static int acer_alg_probe(struct platform_device *pdev)
{
	struct acer_alg_data *data;
	acpi_handle handle = ACPI_HANDLE(&pdev->dev);
	int ret;

	if (!handle)
		return -ENODEV;

	data = devm_kzalloc(&pdev->dev, sizeof(*data), GFP_KERNEL);
	if (!data)
		return -ENOMEM;

	data->handle = handle;
	data->dev = &pdev->dev;
	data->fan_auto = 1;
	data->kbd_power = 1;
	data->kbd_brightness = 100;
	mutex_init(&data->lock);

	ret = guid_parse(DCHU_DSM_UUID_STR, &data->dsm_guid);
	if (ret)
		return ret;

	g_alg = data;
	platform_set_drvdata(pdev, data);

	ret = sysfs_create_groups(&pdev->dev.kobj, acer_alg_groups);
	if (ret)
		return ret;

	data->hwmon_dev = hwmon_device_register_with_info(&pdev->dev,
							  "acer_alg",
							  data,
							  &acer_hwmon_chip_info,
							  NULL);
	if (IS_ERR(data->hwmon_dev)) {
		dev_warn(&pdev->dev, "hwmon registration failed: %ld\n",
			 PTR_ERR(data->hwmon_dev));
		data->hwmon_dev = NULL;
	}

	dev_info(&pdev->dev, "Acer ALG AL15G-53 CLV0001 driver loaded\n");
	return 0;
}

static void acer_alg_remove(struct platform_device *pdev)
{
	struct acer_alg_data *data = platform_get_drvdata(pdev);

	/* Safety: always restore automatic fan control on unload */
	dchu_eval(data, CMD_SET_FAN_AUTO, 0x0F, NULL);

	if (data->hwmon_dev)
		hwmon_device_unregister(data->hwmon_dev);
	sysfs_remove_groups(&pdev->dev.kobj, acer_alg_groups);
	g_alg = NULL;
	dev_info(&pdev->dev, "Acer ALG AL15G-53 CLV0001 driver unloaded (fans restored to auto)\n");
}

static const struct acpi_device_id acer_alg_ids[] = {
	{ "CLV0001", 0 },
	{ "", 0 },
};
MODULE_DEVICE_TABLE(acpi, acer_alg_ids);

static struct platform_driver acer_alg_driver = {
	.probe = acer_alg_probe,
	.remove = acer_alg_remove,
	.driver = {
		.name = DRIVER_NAME,
		.acpi_match_table = ACPI_PTR(acer_alg_ids),
	},
};
module_platform_driver(acer_alg_driver);

MODULE_AUTHOR("Sparsh");
MODULE_DESCRIPTION("Acer ALG AL15G-53 (Clevo CLV0001) Control Center Driver");
MODULE_LICENSE("GPL");
