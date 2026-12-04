// SPDX-License-Identifier: GPL-2.0+

/*
 * steamos-wled: virtual Valve LED strip, backed by userspace
 *
 * This is a derivative work, not an independent reimplementation.
 * The led-class-multicolor registration loop and the custom sysfs
 * attribute group shape (effect, delay, breath_*, patrol_num,
 * color_shift, brightness_scale, enabled) are adapted directly from
 * Valve's real driver for this hardware:
 *
 *   drivers/leds/rgb/leds-valve.c, "Valve LEDs driver"
 *   Copyright (C) 2025 Valve Corporation
 *   Author: Robert Beckett <bob.beckett@collabora.com>
 *   https://github.com/evlaV/linux-integration (GPL-2.0+)
 *
 * What's actually original here is everything to do with there
 * being no real hardware behind it: no regmap, no I/O ports, no EC.
 * Every classdev write just updates an in-memory frame buffer and
 * wakes up userspace via a companion misc character device
 * (/dev/steamos_wled). A userspace daemon opens that device,
 * blocking-reads frames, and is responsible for turning them into
 * actual light - e.g. by speaking WLED's DNRGB UDP protocol to a
 * physical strip of any length.
 *
 * file->private_data is used to stash a u64 generation counter per
 * open fd (see sw_dev_open/read/poll below), cast through uintptr_t.
 * That's only safe on 64-bit pointers - fine for SteamOS's x86-64
 * target, but worth knowing if you ever port this somewhere 32-bit.
 *
 * num_leds is a module parameter rather than Valve's hardcoded 17,
 * since the whole point here is driving a DIY replica that may not
 * match Valve's exact LED count.
 *
 * Copyright (C) 2026 Gildas Le Nadan
 */

#include <linux/atomic.h>
#include <linux/device.h>
#include <linux/fs.h>
#include <linux/kernel.h>
#include <linux/kstrtox.h>
#include <linux/led-class-multicolor.h>
#include <linux/miscdevice.h>
#include <linux/module.h>
#include <linux/mutex.h>
#include <linux/platform_device.h>
#include <linux/poll.h>
#include <linux/slab.h>
#include <linux/stringify.h>
#include <linux/uaccess.h>
#include <linux/wait.h>

#include "steamos_wled.h"

#define DRVNAME "steamos_wled"

/*
 * The classdevs themselves are named "valve-leds[N]", NOT DRVNAME -
 * deliberately matching the real leds-valve.c naming exactly. There's
 * no collision risk: the real driver only binds via a DMI match
 * ("Valve"/"Fremont" or "OEM"/"F7F"), which non-Valve hardware will
 * never satisfy, so the two can never be loaded on the same machine
 * fighting over the same name. Matching the name is what gives any
 * SteamOS userspace component that looks for "valve-leds[N]" by
 * hardcoded path a chance of finding this instead. Note that the current
 * steam client checks for an os release matching steamos before actually
 * looking for the devices, so their existence is not sufficient.
 *
 * The misc bridge device below intentionally keeps the DRVNAME
 * ("steamos_wled") instead, since it has no real-hardware equivalent
 * to match - it's purely our own invention, and should look like it.
 */
#define LED_NAME_PREFIX "valve-leds"

#define SW_NUM_COMPONENTS      3
#define SW_LEDS_DEFAULT        17
#define SW_LEDS_MAX            256
#define SW_BRIGHTNESS_DEFAULT  255
#define SW_BRIGHTNESS_MAX      255
/* Confirmed directly from the real driver's #define VALVE_DELAY_RANGE_MIN/MAX
 * (drivers/leds/rgb/leds-valve.c) - NOT the 1-100 figure from the steamui.so
 * strings dump, which is almost certainly a UI-facing "Speed" percentage
 * that the client scales down to this native 0-20 range before writing to
 * sysfs.
 *
 * This module only stores the raw value - it has no opinion on which
 * direction is "faster". That interpretation (and the empirical finding
 * that different named effects don't even agree on the direction) lives
 * in steamos_wled_bridge.py, around linear_from_delay().
 */
#define SW_DELAY_RANGE_MIN     0
#define SW_DELAY_RANGE_MAX     20

static unsigned int num_leds = SW_LEDS_DEFAULT;
module_param(num_leds, uint, 0444);
MODULE_PARM_DESC(num_leds,
	"Number of virtual multicolor LEDs to expose (default " __stringify(SW_LEDS_DEFAULT) ")");

/* Same effect name list/order as the real leds-valve.c, so the
 * `effect` sysfs file behaves identically for anything already
 * written against the genuine interface.
 */
static const char *const effect_names[] = {
	"patrol", "breath", "factory", "normal", "off", "rainbow", "demo", "manual",
};

struct sw_led {
	struct led_classdev_mc mcdev;
	struct mc_subled rgb[SW_NUM_COMPONENTS];
	int index;
};

struct sw_state {
	struct platform_device *pdev;
	struct miscdevice miscdev;

	struct sw_led *leds;
	unsigned int num_leds;

	/* mirrors the register set in leds-valve.c, minus any hardware
	 * behind it - see steamos_wled.h for the field-by-field mapping.
	 */
	int enabled;
	int effect_index;
	int delay;
	int breath_offset;
	int breath_level;
	int patrol_num;
	int color_shift;
	int brightness_scale;

	u8 *frame;              /* num_leds * 3 bytes, current R,G,B per LED */

	struct mutex lock;      /* protects everything above */
	wait_queue_head_t wait;
	u64 generation;         /* bumped on every state change */
	atomic_t open_count;    /* misc device: single reader at a time */
};

static struct sw_state *sw;

/* ---------------------------------------------------------------- *
 * LED classdev backend - just record into the shared frame buffer
 * ---------------------------------------------------------------- */

static int sw_set_brightness(struct led_classdev *led_cdev, enum led_brightness brightness)
{
	struct led_classdev_mc *mcdev = lcdev_to_mccdev(led_cdev);
	struct sw_led *led = container_of(mcdev, typeof(*led), mcdev);
	u8 *slot;

	led_mc_calc_color_components(mcdev, brightness);

	dev_dbg(led_cdev->dev, "brightness_set index=%d brightness=%u -> rgb=%u,%u,%u\n",
		led->index, brightness,
		led->rgb[0].brightness, led->rgb[1].brightness, led->rgb[2].brightness);

	mutex_lock(&sw->lock);

	slot = &sw->frame[led->index * SW_NUM_COMPONENTS];
	slot[0] = led->rgb[0].brightness;
	slot[1] = led->rgb[1].brightness;
	slot[2] = led->rgb[2].brightness;

	sw->generation++;
	mutex_unlock(&sw->lock);

	wake_up_interruptible(&sw->wait);

	return 0;
}

/* ---------------------------------------------------------------- *
 * Shared sysfs attributes (effect, enabled, delay, ...)
 * Same names/semantics as leds-valve.c's attribute group, but
 * writing straight into sw-> fields instead of a regmap.
 * ---------------------------------------------------------------- */

static ssize_t enabled_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	ssize_t len;

	mutex_lock(&sw->lock);
	len = sysfs_emit(buf, "%d\n", sw->enabled);
	mutex_unlock(&sw->lock);

	return len;
}

static ssize_t enabled_store(struct device *dev, struct device_attribute *attr,
			      const char *buf, size_t count)
{
	bool enabled;
	int ret;

	ret = kstrtobool(buf, &enabled);
	if (ret < 0)
		return ret;

	dev_dbg(dev, "enabled <- %d\n", enabled);

	mutex_lock(&sw->lock);
	sw->enabled = enabled;
	sw->generation++;
	mutex_unlock(&sw->lock);
	wake_up_interruptible(&sw->wait);

	return count;
}

static ssize_t effect_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	ssize_t len = 0;
	int mode;

	mutex_lock(&sw->lock);
	mode = sw->effect_index;
	mutex_unlock(&sw->lock);

	if (mode >= 0 && mode < ARRAY_SIZE(effect_names))
		len = sysfs_emit(buf, "%s\n", effect_names[mode]);

	return len;
}

static ssize_t effect_store(struct device *dev, struct device_attribute *attr,
			     const char *buf, size_t count)
{
	int mode;

	mode = __sysfs_match_string(effect_names, ARRAY_SIZE(effect_names), buf);
	if (mode < 0)
		return mode;

	dev_dbg(dev, "effect <- %s (index %d)\n", effect_names[mode], mode);

	mutex_lock(&sw->lock);
	sw->effect_index = mode;
	sw->generation++;
	mutex_unlock(&sw->lock);
	wake_up_interruptible(&sw->wait);

	/*
	 * Unlike the real EC, we don't animate anything in the kernel.
	 * The bridge daemon is expected to read effect_index + the
	 * delay/patrol_num/breath_*, color_shift parameters below and
	 * render "patrol"/"breath"/"rainbow"/"demo" itself. "manual"
	 * just passes the per-LED frame buffer straight through.
	 */

	return count;
}

static ssize_t effect_index_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	ssize_t len = 0;
	unsigned int i;

	for (i = 0; i < ARRAY_SIZE(effect_names); i++)
		len += sysfs_emit_at(buf, len, "%s ", effect_names[i]);

	if (len)
		buf[len - 1] = '\n';

	return len;
}

static ssize_t delay_range_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	ssize_t len = sysfs_emit(buf, "%d-%d ", SW_DELAY_RANGE_MIN, SW_DELAY_RANGE_MAX);

	if (len)
		buf[len - 1] = '\n';

	return len;
}

static DEVICE_ATTR_RW(enabled);
static DEVICE_ATTR_RW(effect);
static DEVICE_ATTR_RO(effect_index);
static DEVICE_ATTR_RO(delay_range);

/* Generic "small int register" attrs: delay, breath_offset,
 * breath_level, patrol_num, color_shift, brightness_scale.
 * Same pattern as VALVE_LEDS_BYTE_ATTR in leds-valve.c.
 */
static ssize_t byte_field_show(struct device *dev, struct device_attribute *attr, char *buf)
{
	struct dev_ext_attribute *ext = container_of(attr, typeof(*ext), attr);
	int *field = ext->var;
	int val;

	mutex_lock(&sw->lock);
	val = *field;
	mutex_unlock(&sw->lock);

	return sysfs_emit(buf, "0x%02x\n", val);
}

static ssize_t byte_field_store(struct device *dev, struct device_attribute *attr,
				 const char *buf, size_t count)
{
	struct dev_ext_attribute *ext = container_of(attr, typeof(*ext), attr);
	int *field = ext->var;
	unsigned int val;
	int ret;

	ret = kstrtouint(buf, 0, &val);
	if (ret)
		return ret;

	dev_dbg(dev, "%s <- %u\n", attr->attr.name, val);

	mutex_lock(&sw->lock);
	*field = val;
	sw->generation++;
	mutex_unlock(&sw->lock);
	wake_up_interruptible(&sw->wait);

	return count;
}

/* These reference sw->foo, which doesn't exist until probe() has run,
 * so ext->var starts NULL and gets patched in by sw_attrs_init()
 * below rather than at static-initialiser time.
 */
static struct dev_ext_attribute dev_attr_delay =
	{ __ATTR(delay, 0644, byte_field_show, byte_field_store), NULL };
static struct dev_ext_attribute dev_attr_breath_offset =
	{ __ATTR(breath_offset, 0644, byte_field_show, byte_field_store), NULL };
static struct dev_ext_attribute dev_attr_breath_level =
	{ __ATTR(breath_level, 0644, byte_field_show, byte_field_store), NULL };
static struct dev_ext_attribute dev_attr_patrol_num =
	{ __ATTR(patrol_num, 0644, byte_field_show, byte_field_store), NULL };
static struct dev_ext_attribute dev_attr_color_shift =
	{ __ATTR(color_shift, 0644, byte_field_show, byte_field_store), NULL };
static struct dev_ext_attribute dev_attr_brightness_scale =
	{ __ATTR(brightness_scale, 0644, byte_field_show, byte_field_store), NULL };

static void sw_attrs_init(struct sw_state *s)
{
	dev_attr_delay.var             = &s->delay;
	dev_attr_breath_offset.var      = &s->breath_offset;
	dev_attr_breath_level.var       = &s->breath_level;
	dev_attr_patrol_num.var         = &s->patrol_num;
	dev_attr_color_shift.var        = &s->color_shift;
	dev_attr_brightness_scale.var   = &s->brightness_scale;
}

static struct attribute *sw_attrs[] = {
	&dev_attr_effect.attr,
	&dev_attr_effect_index.attr,
	&dev_attr_enabled.attr,
	&dev_attr_delay.attr.attr,
	&dev_attr_delay_range.attr,
	&dev_attr_breath_offset.attr.attr,
	&dev_attr_breath_level.attr.attr,
	&dev_attr_patrol_num.attr.attr,
	&dev_attr_color_shift.attr.attr,
	&dev_attr_brightness_scale.attr.attr,
	NULL,
};
static const struct attribute_group sw_attr_group = {
	.attrs = sw_attrs,
};

/* ---------------------------------------------------------------- *
 * Misc device: userspace bridge daemon reads frames from here
 * ---------------------------------------------------------------- */

static int sw_dev_open(struct inode *inode, struct file *file)
{
	/* Single reader, same convention as uleds - keeps "who's
	 * authoritative for this frame" unambiguous.
	 */
	if (atomic_cmpxchg(&sw->open_count, 0, 1) != 0)
		return -EBUSY;

	file->private_data = (void *)(uintptr_t)0; /* last-seen generation */
	return 0;
}

static int sw_dev_release(struct inode *inode, struct file *file)
{
	atomic_set(&sw->open_count, 0);
	return 0;
}

static size_t sw_frame_size(unsigned int n)
{
	return sizeof(struct steamos_wled_frame_hdr) + n * SW_NUM_COMPONENTS;
}

static ssize_t sw_dev_read(struct file *file, char __user *buf, size_t count, loff_t *ppos)
{
	u64 last_seen = (u64)(uintptr_t)file->private_data;
	struct steamos_wled_frame_hdr hdr;
	size_t frame_size = sw_frame_size(sw->num_leds);
	u8 *packed;
	int ret;

	if (count < frame_size)
		return -EINVAL;

	mutex_lock(&sw->lock);
	while (sw->generation == last_seen) {
		mutex_unlock(&sw->lock);

		if (file->f_flags & O_NONBLOCK)
			return -EAGAIN;

		ret = wait_event_interruptible(sw->wait, sw->generation != last_seen);
		if (ret)
			return ret;

		mutex_lock(&sw->lock);
	}

	packed = kmalloc(frame_size, GFP_KERNEL);
	if (!packed) {
		mutex_unlock(&sw->lock);
		return -ENOMEM;
	}

	hdr.enabled          = sw->enabled;
	hdr.effect_index     = sw->effect_index;
	hdr.delay            = sw->delay;
	hdr.breath_offset    = sw->breath_offset;
	hdr.breath_level     = sw->breath_level;
	hdr.patrol_num       = sw->patrol_num;
	hdr.color_shift      = sw->color_shift;
	hdr.brightness_scale = sw->brightness_scale;
	hdr.num_leds         = cpu_to_le16(sw->num_leds);

	memcpy(packed, &hdr, sizeof(hdr));
	memcpy(packed + sizeof(hdr), sw->frame, sw->num_leds * SW_NUM_COMPONENTS);

	last_seen = sw->generation;
	mutex_unlock(&sw->lock);

	ret = copy_to_user(buf, packed, frame_size);
	kfree(packed);
	if (ret)
		return -EFAULT;

	file->private_data = (void *)(uintptr_t)last_seen;

	return frame_size;
}

static __poll_t sw_dev_poll(struct file *file, poll_table *wait)
{
	u64 last_seen = (u64)(uintptr_t)file->private_data;
	__poll_t mask = 0;

	poll_wait(file, &sw->wait, wait);

	mutex_lock(&sw->lock);
	if (sw->generation != last_seen)
		mask |= EPOLLIN | EPOLLRDNORM;
	mutex_unlock(&sw->lock);

	return mask;
}

static const struct file_operations sw_dev_fops = {
	.owner   = THIS_MODULE,
	.open    = sw_dev_open,
	.release = sw_dev_release,
	.read    = sw_dev_read,
	.poll    = sw_dev_poll,
	.llseek  = noop_llseek,
};

/* ---------------------------------------------------------------- *
 * Probe / init
 * ---------------------------------------------------------------- */

static int sw_probe(struct platform_device *pdev)
{
	unsigned int i, c;
	int ret;

	if (num_leds == 0 || num_leds > SW_LEDS_MAX) {
		dev_err(&pdev->dev, "num_leds=%u out of range (1-%d)\n",
			num_leds, SW_LEDS_MAX);
		return -EINVAL;
	}

	sw = devm_kzalloc(&pdev->dev, sizeof(*sw), GFP_KERNEL);
	if (!sw)
		return -ENOMEM;

	sw->leds = devm_kcalloc(&pdev->dev, num_leds, sizeof(*sw->leds), GFP_KERNEL);
	if (!sw->leds)
		return -ENOMEM;

	sw->frame = devm_kzalloc(&pdev->dev, num_leds * SW_NUM_COMPONENTS, GFP_KERNEL);
	if (!sw->frame)
		return -ENOMEM;

	sw->pdev = pdev;
	sw->num_leds = num_leds;
	sw->enabled = 1;
	sw->effect_index = STEAMOS_WLED_EFFECT_MANUAL;
	sw->brightness_scale = SW_BRIGHTNESS_DEFAULT;
	mutex_init(&sw->lock);
	init_waitqueue_head(&sw->wait);
	atomic_set(&sw->open_count, 0);

	platform_set_drvdata(pdev, sw);
	sw_attrs_init(sw);

	for (i = 0; i < num_leds; i++) {
		struct sw_led *led = &sw->leds[i];

		for (c = 0; c < SW_NUM_COMPONENTS; c++) {
			led->rgb[c].color_index = LED_COLOR_ID_RED + c;
			led->rgb[c].brightness = SW_BRIGHTNESS_DEFAULT;
			led->rgb[c].channel = c;
		}

		led->index = i;
		led->mcdev.led_cdev.name =
			devm_kasprintf(&pdev->dev, GFP_KERNEL, "%s[%d]", LED_NAME_PREFIX, i);
		led->mcdev.led_cdev.brightness = SW_BRIGHTNESS_DEFAULT;
		led->mcdev.led_cdev.max_brightness = SW_BRIGHTNESS_MAX;
		led->mcdev.num_colors = SW_NUM_COMPONENTS;
		led->mcdev.subled_info = led->rgb;
		led->mcdev.led_cdev.brightness_set_blocking = sw_set_brightness;

		ret = devm_led_classdev_multicolor_register(&pdev->dev, &led->mcdev);
		if (ret)
			return ret;

		ret = devm_device_add_group(led->mcdev.led_cdev.dev, &sw_attr_group);
		if (ret)
			return ret;
	}

	/* Single-instance synthetic device - no need for the "%d" suffix
	 * pattern real multi-instance drivers use (pdev->id stays -1
	 * here since we registered with PLATFORM_DEVID_NONE, so
	 * formatting it in would just produce "steamos_wled-1").
	 */
	sw->miscdev.minor = MISC_DYNAMIC_MINOR;
	sw->miscdev.name = DRVNAME;
	sw->miscdev.fops = &sw_dev_fops;
	sw->miscdev.mode = 0444; /* read-only fops, safe for any local user to open */
	ret = misc_register(&sw->miscdev);
	if (ret)
		return ret;

	dev_info(&pdev->dev, "registered %u '%s[N]' LEDs, bridge device is /dev/%s\n",
		 num_leds, LED_NAME_PREFIX, sw->miscdev.name);

	return 0;
}

static void sw_remove(struct platform_device *pdev)
{
	misc_deregister(&sw->miscdev);
}

static struct platform_driver sw_driver = {
	.probe  = sw_probe,
	.remove = sw_remove,
	.driver = {
		.name = DRVNAME,
	},
};

static struct platform_device *sw_pdev;

static int __init sw_init(void)
{
	int ret;

	ret = platform_driver_register(&sw_driver);
	if (ret < 0) {
		pr_err(DRVNAME ": failed to register driver: %d\n", ret);
		return ret;
	}

	sw_pdev = platform_device_register_simple(DRVNAME, -1, NULL, 0);
	if (IS_ERR(sw_pdev)) {
		ret = PTR_ERR(sw_pdev);
		pr_err(DRVNAME ": failed to register device: %d\n", ret);
		platform_driver_unregister(&sw_driver);
		return ret;
	}

	return 0;
}

static void __exit sw_exit(void)
{
	platform_device_unregister(sw_pdev);
	platform_driver_unregister(&sw_driver);
}

module_init(sw_init);
module_exit(sw_exit);

MODULE_AUTHOR("Gildas Le Nadan <3ntr0p13+github@gmail.com>");
MODULE_DESCRIPTION("Virtual Valve-style multicolor LED strip, bridged to userspace/WLED");
MODULE_LICENSE("GPL");
