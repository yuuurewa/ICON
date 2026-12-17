from datetime import datetime, timedelta
from typing import List

import numpy
import xarray as xr
import cartopy.crs as ccrs
from PIL.ImageOps import scale

from constants import *
from helpers import initial_time
from lib.cosmo import ComputedModelData, model_fileset, select_grib_file
from lib.map import BasePlot
from scipy.ndimage import gaussian_filter
from math import floor, ceil
import matplotlib.pyplot as plt
import matplotlib.colors as mcolors
from matplotlib.colors import ListedColormap
from matplotlib.ticker import FuncFormatter


class PlotParameter:
    def __init__(
        self,
        model: ComputedModelData,
        resolution: float,
        data_step_min: int,
        aggregation_hours: List[int],
        model_time: datetime,
    ) -> None:
        self.model = model
        self.lats = model.lats.values
        self.lons = model.lons.values
        self.resolution = resolution
        self.data_step_min = data_step_min
        self.aggregation_hours = aggregation_hours
        self.half_aggregation_hours = list(range(aggregation_hours[0], aggregation_hours[-1] + 1, 12))
        self.model_time = model_time
        self.text_left = f'COSMO-Ru{str(resolution)[0]}Sib ({model.name})'
        self.text_right = f'От {model_time.strftime("%d.%m.%Y %H UTC")}'
        self.plot_map: BasePlot = BasePlot("", "", "")
        self.mesh_grid()

    def mesh_grid(self):
        if len(self.lons.shape) == 1:
            self.lons, self.lats = numpy.meshgrid(self.lons, self.lats)

    def def_map(self, plot_map: BasePlot):
        self.plot_map = plot_map

    def auto_levels(self, data, *, target_levels: int = 12):
        arr = np.asarray(data)
        dmin = np.nanmin(arr)
        dmax = np.nanmax(arr)
        if np.isclose(dmin, dmax):
            return np.linspace(dmin, dmax + 1, 3)
        rng = dmax - dmin
        raw = rng / target_levels
        exp = 10 ** np.floor(np.log10(raw))
        frac = raw / exp
        step = (
            1 * exp if frac < 1.5 else
            2 * exp if frac < 3 else
            5 * exp if frac < 7 else
            10 * exp
        )
        start = np.floor(dmin / step) * step
        end = np.ceil(dmax / step) * step
        return np.arange(start, end + step, step)

    def cloud_to_score(self, cloud):
        score = np.full_like(cloud, 10, dtype=int)

        score[np.isnan(cloud)] = 10

        score[(cloud >= 0) & (cloud < 5)] = 0
        score[(cloud >= 5) & (cloud < 15)] = 1
        score[(cloud >= 15) & (cloud < 25)] = 2
        score[(cloud >= 25) & (cloud < 35)] = 3
        score[(cloud >= 35) & (cloud < 45)] = 4
        score[(cloud >= 45) & (cloud < 55)] = 5
        score[(cloud >= 55) & (cloud < 65)] = 6
        score[(cloud >= 65) & (cloud < 75)] = 7
        score[(cloud >= 75) & (cloud < 85)] = 8
        score[(cloud >= 85) & (cloud < 95)] = 9
        score[(cloud >= 95) & (cloud <= 100)] = 10

        return score

    def lpi_max24(self, hours_step=24, cut=None) -> None:
        description = f"Макс. молниевый потенциал ({hours_step} ч)"
        # title = f"{description}{self.title}"
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Max молн за 24ч, Дж/м2"
        return self._plot_max(name="lpi_max", data_step_minutes=10, cbar=cbar,
                       bounds=lpi_bounds, description=description, cmap_list=lpi_cmap, hours_step=hours_step, cut=cut)

    def sdi2_max24(self, hours_step=24, cut=None) -> None:
        description = f"Индекс суперъячейки (SDI) ({hours_step} ч)"
        # title = f"{}{self.title}"
        cbar = cbar_full[self.resolution]
        cbar["label"] = "SDI_2 за 24 часа, 1/с"
        return self._plot_max(name="sdi_2", data_step_minutes=60, cbar=cbar,
                       bounds=sdi_bounds, description=description, threshold=sdi_threshold, cm="seismic", hours_step=hours_step, cut=cut)

    def hail_max(self, hours_step=24, cut=None) -> None:
        description = f"Макс. град ({hours_step} ч)"
        # title = f"{description}{self.title}"
        cbar = cbar_full[self.resolution]
        cbar["label"] = f"Max диам. града за {hours_step} час(а), мм"
        return self._plot_max(name="dhail_avg", data_step_minutes=5, cbar=cbar,
                       bounds=hail_bounds, description=description, cmap_list=hail_cmap, hours_step=hours_step, cut=cut)

    def gust_max(self, hours_step: int = 24, cut=None) -> None:
        description = "Максимальные порывы ветра"
        cbar = cbar_full[self.resolution].copy()

        if self.resolution == 6.6:
            step = 180
        else:
            step = 60

        return self._plot_max(name="vmax_10m", data_step_minutes=step, cbar=cbar, bounds=gust_bounds,
                              description=description, cmap_list=gust_cmap, hours_step=hours_step, cut=cut)

    def stp_max24(self, hours_step=24, cut=None) -> None:
        description = "Макс. STP"
        # title = f"{description}{self.title}"
        cbar = cbar_full[self.resolution]
        if self.resolution == 6.6:
            step = 180
        else:
            step = 60
        cbar["label"] = "Макс. STP за 24 часа, 1"
        return self._plot_max(name="stp", data_step_minutes=step, cbar=cbar,
                       bounds=stp_levels, description=description, cmap_list=gust_cmap[1:], extend='max', hours_step=hours_step, cut=cut)

    def precip_sum(self, hours_step: int = 24, cut=None) -> None:
        if hours_step == 24:
            hours = self.aggregation_hours
        else:
            hours = self.half_aggregation_hours

        if self.model_time.hour in (6, 18):
            if hours_step == 12:
                hours = [0, 6, 18, 30, 42]
            elif hours_step == 24:
                hours = [0, 18, 42]

        start_hour = hours[0]
        end_hours = hours[1:]

        cbar = cbar_full[self.resolution].copy()
        bounds = [int(v * 3) if v > 1 else v for v in prec_bounds]
        tot_prec_previous = np.zeros(self.lats.shape)
        filenames = []

        for end_hour in end_hours:
            current_hours_step = end_hour - start_hour
            description = f"Осадки за предыдущие {current_hours_step} ч"
            cbar["label"] = f"Осадки за {current_hours_step} ч., мм"
            for _ in model_fileset(start_hour * 60, end_hour * 60, hours_step * 60):
                tot_prec_previous = gaussian_filter(self.model.tot_prec.values, 1)
            for lead_time_minutes in model_fileset(end_hour * 60, end_hour * 60 + 1, 60):
                tot_prec = gaussian_filter(self.model.tot_prec.values, 1) - tot_prec_previous
                tot_prec_previous = gaussian_filter(self.model.tot_prec.values, 1)
                #model_time = initial_time(self.model.time.values)
                fc_time = self.model_time + timedelta(minutes=lead_time_minutes)
                fc_time = fc_time.strftime("%d.%m.%Y %H UTC")
                # title_fc = f"{fc_time}, {title} +({start_hour}-{end_hour})ч"
                tot_prec = np.ma.masked_where(tot_prec < 0.02, tot_prec)
                lead_time = f"({start_hour}-{end_hour})"
                self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
                c = self.plot_map.draw_contourf(tot_prec, self.lats, self.lons, bounds,
                                           cmap_list=prec_cmap, extend='both')
                self.plot_map.draw_colorbar(c, cbar, bounds)
                if hours_step == 24:
                    if cut:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_SUM_tot_prec_{end_hour+1:03d}"))
                    else:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_SUM_tot_prec_{end_hour+1:03d}"))
                else:
                    if cut:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_SUM_tot_prec_{end_hour:03d}"))
                    else:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_SUM_tot_prec_{end_hour:03d}"))
                start_hour = end_hour
        return filenames

    def _plot_max(self, *, name: str, data_step_minutes: int, cbar: dict, bounds: tuple, description: str,
                  threshold: float = None, hours_step: int = 24, cut=None, **kwargs) -> None:
        da = xr.DataArray()

        if hours_step == 24:
            hours = self.aggregation_hours
        else:
            hours = self.half_aggregation_hours

        if self.model_time.hour in (6, 18):
            if hours_step == 12:
                hours = [0, 6, 18, 30, 42]
            elif hours_step == 24:
                hours = [0, 18, 42]

        start_hours = hours[:-1]
        end_hours = hours[1:]
        filenames = []

        for j, start_hour in enumerate(start_hours):
            current_hours_step = end_hours[j] - start_hour
            current_description = (
                f"{description} за {current_hours_step} ч"
            )
            cbar_current = cbar.copy()
            cbar_current["label"] = (
                f"Макс. порывы ветра за {current_hours_step} ч., м/с"
            )

            for i, lead_time_minutes in enumerate(
                    model_fileset(
                        start_hour * 60,
                        end_hours[j] * 60 + 1,
                        data_step_minutes
                    )):

                parameter = getattr(self.model, name).array
                lead_time_hours = lead_time_minutes / 60

                if lead_time_hours == end_hours[j]:
                    da = xr.concat([da, parameter], "time")

                    fc_time = self.model_time + timedelta(minutes=lead_time_minutes)
                    fc_time = fc_time.strftime("%d.%m.%Y %H UTC")

                    lead_time = f"({start_hour}-{int(lead_time_hours)})"

                    self.plot_map.create(self.text_left, self.text_right, current_description, fc_time, lead_time,
                                         self.resolution)

                    if threshold:
                        min_values = np.where(np.abs(da.min(dim="time").values) >= threshold, da.min(dim="time"), np.nan)
                        self.plot_map.draw_contourf(min_values, self.lats, self.lons, bounds, **kwargs)
                        max_values = np.where(np.abs(da.max(dim="time").values) >= threshold, da.max(dim="time"), np.nan)
                        c = self.plot_map.draw_contourf(max_values, self.lats, self.lons, bounds, **kwargs)
                    else:
                        values = da.max(dim="time")
                        c = self.plot_map.draw_contourf(values, self.lats, self.lons, bounds, **kwargs)

                    self.plot_map.draw_colorbar(c, cbar_current, bounds)

                    if hours_step == 24:
                        if cut:
                            filenames.append(self.plot_map.save(
                                f"{self.model.name}_{self.resolution}_{cut}_MAX_{name}_{int(lead_time_hours) + 1:03d}"
                            ))
                        else:
                            filenames.append(self.plot_map.save(
                                f"{self.model.name}_{self.resolution}_MAX_{name}_{int(lead_time_hours) + 1:03d}"
                            ))
                    else:
                        if cut:
                            filenames.append(self.plot_map.save(
                                f"{self.model.name}_{self.resolution}_{cut}_MAX_{name}_{int(lead_time_hours):03d}"
                            ))
                        else:
                            filenames.append(self.plot_map.save(
                                f"{self.model.name}_{self.resolution}_MAX_{name}_{int(lead_time_hours):03d}"
                            ))

                    da = xr.DataArray()

                if lead_time_hours == start_hours[j]:
                    da = parameter

                elif lead_time_hours != end_hours[j]:
                    da = xr.concat([da, parameter], "time")
        return filenames

    def stp(self, fc_time, lead_time, cut=None) -> None:
        description = "Индекс суперъячейки (SDI), параметр значимых торнадо (STP)"

        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        stp = self.plot_map.draw_contour(self.model.stp, self.lats, self.lons, stp_levels, stp_clr[2:], clabel=False)

        if self.resolution == 2.2:
            sdi2 = self.plot_map.draw_contourf(self.model.sdi_2.values, self.lats, self.lons, sdi_bounds, cm="seismic",
                                           opacity=0.9)
            cbar = cbar_h_left
            cbar["label"] = "SDI, 1/с"
            self.plot_map.draw_colorbar(sdi2, cbar, sdi_bounds)
        cbar = cbar_h_right
        cbar["label"] = "STP, 1"

        if len(stp.levels) > 1:
            self.plot_map.draw_colorbar(stp, cbar, stp_levels)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_stp_{lead_time}")

    def scp(self, fc_time, lead_time, cut=None) -> None:
        description = "SuperCell Composite Parameter"

        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        scp = self.plot_map.draw_contourf(self.model.scp, self.lats, self.lons, scp_levels, cmap_list=gust_cmap)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "SCP, 1"
        self.plot_map.draw_colorbar(scp, cbar, scp_levels)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_scp_{lead_time}")

    def precipitation(self, fc_time, lead_time, cut=None) -> None:
        scale = self.data_step_min / 60
        sc = "предыдущий" if scale == 1 else "предыдущие"
        description = f"Осадки за {sc} {int(scale)} ч, облачность среднего яруса, давление на уровне моря"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        if self.resolution == 2.2:
            precip_bounds = prec_bounds
        else:
            precip_bounds = [v * 2 for v in prec_bounds]
        if self.plot_map.__class__.__name__ == 'Map6kmES':
            description = (
                f"Осадки за {sc} {int(scale)} ч, облачность среднего яруса,\n"
                "давление на уровне моря"
            )
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        sigma = 15 if self.resolution == 2.2 else 6
        cl = gaussian_filter(self.model.clcm.values, sigma=6)
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        cl_score = self.cloud_to_score(cl)
        pmsl = pmsl_sm / 100
        # cv = self.plot_map.draw_contourf(cl_score, self.lats, self.lons, cl_lvl, cmap_list=plt.cm.gist_yarg, extend=None)
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        clcm = self.plot_map.draw_contourf(cl_score, self.lats, self.lons, cl_lvl, cmap_list=plt.cm.gist_yarg,
                                           opacity=0.5, extend=None)
        lead_time_min = int(lead_time) * 60
        previous_lead_time = lead_time_min - self.data_step_min
        next_lead_time = lead_time_min + self.data_step_min
        if previous_lead_time > 0:
            for _ in model_fileset(previous_lead_time, lead_time_min, self.data_step_min):
                previous_prec = gaussian_filter(self.model.tot_prec.values, 1)
            for _ in model_fileset(lead_time_min, next_lead_time, self.data_step_min):
                prec = gaussian_filter(self.model.tot_prec.values, 1) - previous_prec
        else:
            prec = gaussian_filter(self.model.tot_prec.values, 1)

        critical_values = np.where(prec >= 0.1, prec, np.nan)
        if np.count_nonzero(~np.isnan(critical_values)) > 20:
            prec_for_plot = np.where(prec >= precip_bounds[0], prec, np.nan)
            prec = self.plot_map.draw_contourf(prec_for_plot, self.lats, self.lons, precip_bounds, cmap_list=prec_cmap, extend='both')
            cbar = cbar_h_right
            cbar["label"] = f"Осадки за {int(scale)}ч., мм"
            self.plot_map.draw_colorbar(prec, cbar, precip_bounds)
            cbar = cbar_h_left
            cbar["label"] = "Облачность ср. яруса, балл"
            self.plot_map.draw_colorbar(clcm, cbar, cl_lvl)
        else:
            cbar = cbar_h_left
            cbar["label"] = "Облачность ср. яруса, балл"
            self.plot_map.draw_colorbar(clcm, cbar, cl_lvl)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_tot_prec_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_tot_prec_{lead_time}")

    def dbz(self, fc_time, lead_time, cut=None) -> None:
        description = "Макс. радиолокационная отражаемость"

        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        if self.resolution == 2.2:
            dbz_max = self.model.dbz(lead_time)
        else:
            dbz_max = self.model.dbz_ctmax.values
        dbz = self.plot_map.draw_contourf(dbz_max, self.lats, self.lons, dbz_bounds, cmap_list=dbz_cmap, extend='max')
        cbar = cbar_full[self.resolution]
        if self.resolution == 2.2:
            cbar["label"] = "Max отражаемость, dbZ (за 1 час)"
        else:
            cbar["label"] = "Max отражаемость, dbZ (за 3 часа)"
        self.plot_map.draw_colorbar(dbz, cbar, dbz_bounds)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_dbz_ctmax_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_dbz_ctmax_{lead_time}")

    def wind_gust(self, fc_time, lead_time, cut=None) -> None:
        description = "Ветер и порывы ветра, давление на уровне моря"

        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        sigma = 15 if self.resolution == 2.2 else 6
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        pmsl = pmsl_sm / 100
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        vmax = self.plot_map.draw_contourf(self.model.vmax_10m.values, self.lats, self.lons, gust_bounds,
                                       cmap_list=gust_cmap)
        if self.resolution == 2.2:
            self.plot_map.draw_barbs(self.model.u_10m.values, self.model.v_10m.values,
                                 self.lats, self.lons, scale=20)
        else:
            self.plot_map.draw_barbs(self.model.u_10m.values, self.model.v_10m.values,
                                 self.lats, self.lons, scale=25)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Порыв ветра, м/с"
        self.plot_map.draw_colorbar(vmax, cbar, gust_bounds)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_wind_gust_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_wind_gust_{lead_time}")

    def lpi(self, fc_time, lead_time, cut=None) -> None:
        description = "Макс. молниевый потенциал"

        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        lpi_max = self.model.lpi(lead_time)
        lpi = self.plot_map.draw_contourf(lpi_max, self.lats, self.lons, lpi_bounds, cmap_list=lpi_cmap)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Max молн, Дж/м2 (за 1 час)"
        self.plot_map.draw_colorbar(lpi, cbar, lpi_bounds)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_lpi_max_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_lpi_max_{lead_time}")

    def t2m(self, fc_time, lead_time, cut=None) -> None:
        description = "Температура воздуха (2 м)"

        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        if self.model.name == "ICON":
            t, lons, lats = self.model.t_2m_grb2.smoothed_values(10)
        else:
            t, lons, lats = self.model.t_2m.smoothed_values(10)
        month = datetime.strptime(fc_time, "%d.%m.%Y %H %Z").month
        season = "warm" if 4 <= month <= 9 else "cold"
        self.plot_map.draw_contour(t - 273.15, lats, lons, t_levels[(season, self.resolution)], 'black', linewidth=0.2)
        t2m = self.plot_map.draw_contourf(t - 273.15, lats, lons, t_levels[(season, self.resolution)], cm="nipy_spectral")
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Температура воздуха 2м,°C"
        self.plot_map.draw_colorbar(t2m, cbar, t_levels[(season, self.resolution)])
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_t2m_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_t2m_{lead_time}")

    def rh2m(self, fc_time, lead_time) -> None:
        description = "Относительная влажность (2 м)"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        rh = gaussian_filter(self.model.rh_2m.values, sigma=6)
        sigma = 15 if self.resolution == 2.2 else 6
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        pmsl = pmsl_sm / 100
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        cr = self.plot_map.draw_contourf(rh, self.lats, self.lons, levels_rh, cm=plt.cm.YlGnBu, extend=None)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Отн. влажность, %"
        self.plot_map.draw_colorbar(cr, cbar, levels_rh)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_rh2m_{lead_time}")

    def t_level(self, fc_time, lead_time, level: int, cut=None) -> None:
        description = f"Температура на уровне {level} гПа"
        month = datetime.strptime(fc_time, "%d.%m.%Y %H %Z").month
        season = "warm" if 4 <= month <= 9 else "cold"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        t = gaussian_filter(self.model.t_lvl(level).values, sigma=5)
        fi = gaussian_filter(self.model.fi_lvl(level).values, sigma=5)
        t_cels = t - 273.15
        fi_dam = fi / 9.80665 / 10
        t_min, t_max = level_temp.get((season, self.resolution, level), (floor(np.nanmin(t_cels)), ceil(np.nanmax(t_cels))))
        levels_t = np.arange(t_min, t_max + 0.1, 2)
        cmap = plt.get_cmap("nipy_spectral", 34)
        colors = [cmap(i) for i in range(cmap.N)]
        ct = self.plot_map.draw_contourf(t_cels, self.lats, self.lons, levels_t, cmap_list=colors)
        cf = self.plot_map.draw_contour(fi_dam, self.lats, self.lons, fi_levels[level], 'saddlebrown', linewidth=1)
        for label in cf.labelTexts:
            label.set_fontsize(8.5)
            label.set_bbox(dict(facecolor='white', edgecolor='none', pad=1))
        cbar = cbar_full[self.resolution]
        cbar["label"] = f"Температура на уровне {level} гПа,°C"
        self.plot_map.draw_colorbar(ct, cbar, levels_t)
        handles = [plt.Line2D([0], [0], color='saddlebrown', lw=2, label='Геопотенциальная высота (дам)')]
        h = 1.03 if cut else 1.05
        self.plot_map.ax.legend(handles=handles, loc='upper left', bbox_to_anchor=(-0.008, h), fontsize=9,
                                frameon=True)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_t{level}_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_t{level}_{lead_time}")

    def rh_level(self, fc_time, lead_time, level: int) -> None:
        description = f"Относительная влажность на уровне {level} гПа"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        rh = gaussian_filter(self.model.rh_lvl(level).values, sigma=5)
        fi = gaussian_filter(self.model.fi_lvl(level).values, sigma=5)
        fi_dam = fi / 9.80665 / 10
        crh = self.plot_map.draw_contourf(rh, self.lats, self.lons, levels_rh, cm=plt.cm.YlGnBu, extend=None)
        cf = self.plot_map.draw_contour(fi_dam, self.lats, self.lons, fi_levels[level], 'saddlebrown')
        for label in cf.labelTexts:
            label.set_fontsize(8.5)
            label.set_bbox(dict(facecolor='white', edgecolor='none', pad=1))
        cbar = cbar_full[self.resolution]
        cbar["label"] = f"Отн. влажность на уровне {level} гПа, %"
        self.plot_map.draw_colorbar(crh, cbar, levels_rh)
        handles = [plt.Line2D([0], [0], color='saddlebrown', lw=2, label='Геопотенциальная высота (дам)')]
        self.plot_map.ax.legend(handles=handles, loc='upper left', bbox_to_anchor=(-0.008, 1.05), fontsize=9, frameon=True)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_relhum{level}_{lead_time}")

    def wind_level(self, fc_time, lead_time, level: int, cut=None) -> None:
        description = f"Ветер на уровне {level} гПа"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        if level==300:
            self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        else:
            self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution, right_pos=0.92)

        u = self.model.u_lvl(level)
        v = self.model.v_lvl(level)
        fi = gaussian_filter(self.model.fi_lvl(level).values, sigma=5)
        fi_dam = fi / 9.80665 / 10
        wind_speed = np.sqrt(u.values ** 2 + v.values ** 2)
        if level==300:
            if self.resolution == 2.2:
                barb = self.plot_map.draw_contourf(wind_speed, u.lats, u.lons, wind_h300_levels,
                                                   cmap_list=wind_h300_cmap, extend='max')
            else:
                lons_2d, lats_2d = np.meshgrid(u.lons, u.lats)
                barb = self.plot_map.draw_contourf(wind_speed, lats_2d, lons_2d, wind_h300_levels,
                                               cmap_list=wind_h300_cmap, extend='max')
            cbar = cbar_full[self.resolution]
            cbar["label"] = f"Скорость ветра, м/с"
            self.plot_map.draw_colorbar(barb, cbar, wind_h300_levels)
        cf = self.plot_map.draw_contour(fi_dam, self.lats, self.lons, fi_levels[level], 'saddlebrown')
        if self.resolution == 2.2:
            self.plot_map.draw_barbs(u.values, v.values, self.lats, self.lons, scale=20)
        else:
            self.plot_map.draw_barbs(u.values, v.values, self.lats, self.lons, scale=25)
        handles = [plt.Line2D([0], [0], color='saddlebrown', lw=2, label='Геопотенциальная высота (дам)')]
        self.plot_map.ax.legend(handles=handles, loc='upper left', bbox_to_anchor=(-0.008, 1.03), fontsize=9, frameon=True)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_wind{level}_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_wind{level}_{lead_time}")

    def wz_level(self, fc_time, lead_time, level: int):
        description = f"Вертикальная скорость на уровне {level} гПа"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        w = gaussian_filter(self.model.w_lvl(level).values, sigma=5)
        w[(w > -0.05) & (w < 0.05)] = 0.0
        fi = gaussian_filter(self.model.fi_lvl(level).values, sigma=5)
        fi_dam = fi / 9.80665 / 10
        cmap = mcolors.ListedColormap(wz_colors[self.resolution])
        norm = mcolors.BoundaryNorm(wz_levels[self.resolution], cmap.N)
        cw = plt.pcolormesh(self.lons, self.lats, w, cmap=cmap, norm=norm, shading="auto", transform=ccrs.PlateCarree())
        zero = np.isclose(w, 0.0)
        plt.pcolormesh(
            self.lons, self.lats,
            np.where(zero, 1, np.nan),
            cmap=mcolors.ListedColormap(["#FFFFFF"]),
            shading="auto", transform=ccrs.PlateCarree()
        )
        cf = self.plot_map.draw_contour(fi_dam, self.lats, self.lons, fi_levels[level], 'saddlebrown')
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Вертикальная скорость, м/с"
        self.plot_map.draw_colorbar(cw, cbar, wz_levels[self.resolution])
        handles = [plt.Line2D([0], [0], color='saddlebrown', lw=2, label='Геопотенциальная высота (дам)')]
        self.plot_map.ax.legend(handles=handles, loc='upper left', bbox_to_anchor=(-0.008, 1.06), fontsize=9, frameon=True)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_wz{level}_{lead_time}")

    def vis(self, fc_time, lead_time) -> None:
        description = "Приземная видимость"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        vis = gaussian_filter(self.model.vis.values, sigma=6)
        vis[vis > 10001.0] = np.nan
        sigma = 15 if self.resolution == 2.2 else 6
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        pmsl = pmsl_sm / 100
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        cv = self.plot_map.draw_contourf(vis, self.lats, self.lons, levels_vis, cmap_list=vis_colors, extend=None)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Видимость, м"
        self.plot_map.draw_colorbar(cv, cbar, levels_vis)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_vis_{lead_time}")

    def cloud(self, fc_time, lead_time, level: str, cut=None) -> None:
        if level=='clcl' or level=='clcm' or level=='clch':
            description = f"Облачность {cl_desc[level]} яруса"
        elif level=='clct':
            description = cl_desc[level]
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        cl_da = self.model.get_cloud(level)
        cl = gaussian_filter(cl_da.values, sigma=6)
        sigma = 15 if self.resolution == 2.2 else 6
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        cl_score = self.cloud_to_score(cl)
        pmsl = pmsl_sm / 100
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        cv = self.plot_map.draw_contourf(cl_score, self.lats, self.lons, cl_lvl, cmap_list=plt.cm.gist_yarg, extend=None)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Облачность, балл"
        self.plot_map.draw_colorbar(cv, cbar, cl_lvl)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_{level}_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{level}_{lead_time}")

    def cl_type(self, fc_time, lead_time, type: str, cut=None) -> None:
        if type=='hbas_con':
            description = f"Нижняя граница конвективной облачности"
        elif type=='htop_con':
            description = f"Верхняя граница конвективной облачности"
        elif type=='ceiling':
            description = f"Высота нижней границы общей облачности (≥ 5 баллов)"
        elif type=='cdct':
            description = f"Высота верхней границы общей облачности (≥ 5 баллов)"
        elif type=='echotop':
            description = f"Высота верхней границы радиолокационного эха ≥ 18 dBZ"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        type_cl = getattr(self.model, type)
        cloud_cover = type_cl.values - self.model.hsurf.values
        cloud_cover[cloud_cover > 18001.0] = np.nan
        cloud_cover[cloud_cover < 0] = np.nan
        sigma = 20 if self.resolution == 2.2 else 6
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        pmsl = pmsl_sm / 100
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        if type=='htop_con' or type=='cdct' or type=='echotop':
            cc = self.plot_map.draw_contourf(cloud_cover, self.lats, self.lons, levels_cl_cov,
                                             cmap_list=cl_cov_colors[::-1], extend='max')
        elif type=='hbas_con':
            cc = self.plot_map.draw_contourf(cloud_cover, self.lats, self.lons, levels_hbas_con,
                                             cmap_list=cl_cov_colors, extend='max')
        else:
            cc = self.plot_map.draw_contourf(cloud_cover, self.lats, self.lons, levels_cl_cov, cmap_list=cl_cov_colors,
                                             extend='max')
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Высота, м"
        if type == 'hbas_con':
            self.plot_map.draw_colorbar(cc, cbar, levels_hbas_con)
        else:
            self.plot_map.draw_colorbar(cc, cbar, levels_cl_cov)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_{type}_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{type}_{lead_time}")

    def dp2m(self, fc_time, lead_time) -> None:
        description = "Дефицит точки росы (2 м)"
        # title = f"{fc_time}, {description}{self.title} +{lead_time}"
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        t = gaussian_filter(self.model.t_2m_grb2.values, sigma=6)
        td = gaussian_filter(self.model.td_2m.values, sigma=6)
        d = t - td
        levels_d = np.arange(floor(d.min()), ceil(d.max()) + 0.1, 2)
        cmap = plt.get_cmap("summer", 256)
        colors = [cmap(i) for i in range(cmap.N)]
        sigma = 15 if self.resolution == 2.2 else 6
        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        pmsl = pmsl_sm / 100
        self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy')
        cd = self.plot_map.draw_contourf(d, self.lats, self.lons, levels_d, cmap_list=colors, extend=None)
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Дефицит точки росы"
        self.plot_map.draw_colorbar(cd, cbar, levels_d)
        return self.plot_map.save(f"{self.model.name}_{self.resolution}_dew_point_{lead_time}")

    def phase(self, fc_time, lead_time, cut=None) -> None:
        scale = self.data_step_min / 60
        sc = "предыдущий" if scale == 1 else "предыдущие"
        description = f"Преобладающая фаза осадков за {sc} {int(scale)} ч"

        TRACE_COMPONENT = 0.01  # компоненты меньше 0.01 мм считаем следовыми
        MIN_TOTAL = 0.05  # осадки меньше 0.05 мм за час не отображаем
        MIN_PHASE_SHARE = 0.10  # минимальная доля каждой фазы для смешанных осадков

        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution,
                             right_pos=1.085)
        rain_gsp = self.model.rain_gsp
        curr_rain = (self.model.rain_con.values + self.model.rain_gsp.values)
        curr_snow = (self.model.snow_con.values + self.model.snow_gsp.values)

        if getattr(self, "_prev_lead_time", None) is None:
            rain = curr_rain
            snow = curr_snow
        else:
            rain = curr_rain - self._prev_rain
            snow = curr_snow - self._prev_snow

        self._prev_rain = curr_rain
        self._prev_snow = curr_snow
        self._prev_lead_time = lead_time
        rain = np.maximum(rain, 0.0)
        snow = np.maximum(snow, 0.0)
        rain = np.where(rain < TRACE_COMPONENT, 0.0, rain)
        snow = np.where(snow < TRACE_COMPONENT, 0.0, snow)
        total = rain + snow
        p_rain = np.divide(rain,total,out=np.zeros_like(total),where=total > 0)
        p_snow = np.divide(snow, total, out=np.zeros_like(total), where=total > 0)
        has_precipitation = total >= MIN_TOTAL
        has_rain = rain > 0
        has_snow = snow > 0
        mixed_mask = (has_precipitation & has_rain & has_snow & (p_rain >= MIN_PHASE_SHARE) & (p_snow >= MIN_PHASE_SHARE))
        rain_mask = (has_precipitation & ~mixed_mask & (rain > snow))
        snow_mask = (has_precipitation & ~mixed_mask & (snow > rain))
        rain_only = np.where(rain_mask, total, np.nan)
        snow_only = np.where(snow_mask, total, np.nan)
        mixed = np.where(mixed_mask, total, np.nan)

        if self.resolution == 2.2:
            sigma = 15
            lons = rain_gsp.lons.values
            lats = rain_gsp.lats.values
        else:
            sigma = 6
            lons, lats = np.meshgrid(rain_gsp.lons.values, rain_gsp.lats.values)

        pmsl_sm = gaussian_filter(self.model.pmsl.values, sigma)
        pmsl = pmsl_sm / 100
        pm = self.plot_map.draw_contour(pmsl, self.lats, self.lons, pmsl_levels[self.resolution], 'navy', zorder=20)
        cr = self.plot_map.draw_contourf(rain_only, lats, lons, phase_levels, cmap_list=cmap_phase['rain'],
                                         extend='both', zorder=10)
        cs = self.plot_map.draw_contourf(snow_only, lats, lons, phase_levels, cmap_list=cmap_phase['snow'],
                                         extend='both', zorder=10)
        cm = self.plot_map.draw_contourf(mixed, lats, lons, phase_levels, cmap_list=cmap_phase['mixed'],
                                         extend='both', zorder=10)
        cfs = {
            'rain': cr,
            'snow': cs,
            'mixed': cm
        }

        for label in pm.labelTexts:
            label.set_zorder(30)

        x0 = 0.86
        cbar_width = 0.02
        cbar_height = 0.65
        cbar_y = 0.17
        cbar_pad = 0.06

        for i, key in enumerate(['rain', 'snow', 'mixed']):
            cbar_cfg = {
                "cax": [
                    x0 + i * (cbar_width + cbar_pad),
                    cbar_y,
                    cbar_width,
                    cbar_height
                ],
                "orientation": "vertical",
                "label": phase_labels[key]
            }

            self.plot_map.draw_colorbar(c=cfs[key], cbar=cbar_cfg, levels=phase_levels)
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_phase_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_phase_{lead_time}")

    def h_snow_sum(self, hours_step: int = 24, cut=None) -> None:
        description = f"Прирост снежного покрова за предыдущие {hours_step} ч"
        # title = f"{description} за {hours_step} часа(ов){self.title}"
        cbar = cbar_full[self.resolution]
        cbar["label"] = f"Высота снежного покрова за {hours_step} ч., cм"
        if hours_step == 24:
            hours = self.aggregation_hours
        else:
            hours = self.half_aggregation_hours
        start_hour = hours[0]
        end_hours = hours[1:]
        tot_snow_previous = np.zeros(self.lats.shape)
        filenames = []
        for end_hour in end_hours:
            for _ in model_fileset(start_hour * 60, end_hour * 60, hours_step * 60):
                tot_snow_previous = gaussian_filter(self.model.h_snow.values*100, 1)
            for lead_time_minutes in model_fileset(end_hour * 60, end_hour * 60 + 1, 60):
                tot_snow = gaussian_filter(self.model.h_snow.values*100, 1) - tot_snow_previous
                tot_snow_previous = gaussian_filter(self.model.h_snow.values*100, 1)
                # model_time = initial_time(self.model.time.values)
                fc_time = self.model_time + timedelta(minutes=lead_time_minutes)
                fc_time = fc_time.strftime("%d.%m.%Y %H UTC")
                # title_fc = f"{fc_time}, {title} +({start_hour}-{end_hour})ч"
                tot_snow = np.ma.masked_where(tot_snow < 0.1, tot_snow)
                lead_time = f"({start_hour}-{end_hour})"
                self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
                snow_cmap = ListedColormap(snow_colors[:-1])
                snow_cmap.set_under('white')
                snow_cmap.set_over(snow_colors[-1])
                snow_norm = mcolors.BoundaryNorm(snow_bounds, snow_cmap.N)
                c = self.plot_map.ax.pcolormesh(self.lons, self.lats, tot_snow, cmap=snow_cmap, norm=snow_norm,
                                                shading="auto", transform=ccrs.PlateCarree())
                ch = self.plot_map.draw_colorbar(c, cbar, snow_bounds, extend="both")
                ch.ax.yaxis.set_major_formatter(FuncFormatter(
                        lambda value, pos: "0.1"
                        if np.isclose(value, 0.1)
                        else f"{value:.0f}"))
                if hours_step == 24:
                    if cut:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_SUM_tot_snow_{end_hour + 1:03d}"))
                    else:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_SUM_tot_snow_{end_hour + 1:03d}"))
                else:
                    if cut:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_SUM_tot_snow_{end_hour:03d}"))
                    else:
                        filenames.append(self.plot_map.save(f"{self.model.name}_{self.resolution}_SUM_tot_snow_{end_hour:03d}"))
                start_hour = end_hour
        return filenames

    def h_snow_it(self, fc_time, lead_time, cut=None) -> None:
        description = "Снежный покров"
        cbar = cbar_full[self.resolution]
        cbar["label"] = "Высота снежного покрова, cм"
        tot_snow = gaussian_filter(self.model.h_snow.values * 100, 1)
        tot_snow = np.ma.masked_where(tot_snow < 0.1, tot_snow)
        self.plot_map.create(self.text_left, self.text_right, description, fc_time, lead_time, self.resolution)
        snow_cmap = ListedColormap(snow_colors[:-1])
        snow_cmap.set_bad("white")
        snow_cmap.set_under("white")
        snow_cmap.set_over(snow_colors[-1])
        snow_norm = mcolors.BoundaryNorm(h_snow_bounds, ncolors=snow_cmap.N, clip=False)
        c = self.plot_map.ax.pcolormesh(self.lons, self.lats, tot_snow, cmap=snow_cmap, norm=snow_norm,
                                        shading="auto", transform=ccrs.PlateCarree())
        self.plot_map.draw_colorbar(c, cbar, h_snow_bounds, extend="both")
        if cut:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_{cut}_h_snow_{lead_time}")
        else:
            return self.plot_map.save(f"{self.model.name}_{self.resolution}_h_snow_{lead_time}")