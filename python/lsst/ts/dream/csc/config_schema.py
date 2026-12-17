# This file is part of ts_dream.
#
# Developed for the Vera C. Rubin Observatory Telescope and Site Systems.
# This product includes software developed by the LSST Project
# (https://www.lsst.org).
# See the COPYRIGHT file at the top-level directory of this distribution
# for details of code ownership.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE. See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program. If not, see <https://www.gnu.org/licenses/>.

__all__ = ["CONFIG_SCHEMA"]

import yaml

CONFIG_SCHEMA = yaml.safe_load("""
    $schema: http://json-schema.org/draft-07/schema#
    $id: https://github.com/lsst-ts/ts_dream/blob/master/python/lsst/ts/dream/csc/config_schema.py
    # title must end with one or more spaces followed by the schema version, which must begin with "v"
    title: DREAM v8
    description: Schema for DREAM configuration files
    type: object
    properties:
      host:
        description: IP address of the TCP/IP interface
        type: string
        format: hostname
        default: "127.0.0.1"
      port:
        description: Port number of the TCP/IP interface
        type: integer
        default: 5000
      connection_timeout:
        description: Time limit for connecting to the TCP/IP interface (sec)
        type: number
        exclusiveMinimum: 0
        default: 10
      read_timeout:
        description: Time limit for reading data from the TCP/IP interface (sec)
        type: number
        exclusiveMinimum: 0
        default: 10
      reconnect_timeout:
        description: >-
          Time limit for reconnecting to the TCP/IP interface after a
          disconnect is detected, before faulting the CSC (sec)
        type: number
        exclusiveMinimum: 0
        default: 600
      poll_interval:
        description: Interval for polling the weather station (sec)
        type: number
        exclusiveMinimum: 0
        default: 10
      ess_index:
        description: Index for the ESS CSC to poll
        type: number
        minimum: 0
        default: 301
      battery_low_threshold:
        description: Percent charge on the UPS battery that is considered "low"
        type: number
        minimum: 0
        exclusiveMaximum: 100
        default: 25
      s3instance:
        description: >-
          Large File Annex S3 instance, for example "cp", "tuc" or  "ls".
        type: string
        pattern: "^[a-z0-9][.a-z0-9]*[a-z0-9]$"
      data_product_host:
        description: >
          Mapping of directions to servers where DREAM data are located.
          Each key corresponds to a direction (N, S, E, W, C) and maps to
          a hostname.
        type: object
        properties:
          N:
            type: string
          S:
            type: string
          E:
            type: string
          W:
            type: string
          C:
            type: string
          B:
            type: string
        required: [N, S, E, W, C, B]
        additionalProperties: false
      data_product_path:
        description: Local filesystem path for fallback storage of data products
        type: string
      run_data_product_loop:
        description: If true, the CSC should collect data products from DREAM
        type: boolean
      skip_tmpdata_products:
        description: >-
          If true, the CSC should not save data products from DREAM that have
          a file path starting with "/tmpdata/".
        type: boolean
      weather_limits:
        description: Flags to enable or disable individual weather checks
        type: object
        properties:
          use_wind:
            description: Whether to use wind speed in the weather decision
            type: boolean
            default: true
          use_humidity:
            description: Whether to use humidity in the weather decision
            type: boolean
            default: true
          use_precipitation:
            description: Whether to use precipitation (rain/snow) in the weather decision
            type: boolean
            default: false
        required:
          - use_wind
          - use_humidity
          - use_precipitation
        additionalProperties: false
      simulated_data_products:
        description: >-
          Data products that the mock DREAM publishes in simulation mode.
          "off" publishes none. "random" publishes raw frames, calibrations
          and cloud maps on DREAM's real schedule, with a random sky set by
          simulation_mode_parameters.random. "replay" publishes the files in
          cloudmaps_dir in turn, at night. Ignored when not in simulation
          mode.
        # YAML reads an unquoted off as false.
        enum: ["off", false, random, replay]
        default: "off"
      cloudmaps_dir:
        description: >-
          Directory that holds the cloud map files for "replay" mode. Files
          with the same name apart from the suffix, such as a map's .hdf5
          and .fits.gz files, are published together, in sorted order,
          starting over after the last.
        type: string
        default: ""
      simulation_mode_parameters:
        description: Settings for simulated data products.
        type: object
        additionalProperties: false
        properties:
          cadence:
            description: >-
              Seconds between cloud maps. In "random" mode, maps come at the
              end of a block of frames, the first at or after each multiple
              of cadence from the night's first map. If absent, there is a
              map for every block of 5 frames, about every 31.9 seconds, as
              DREAM does.
            type: number
            exclusiveMinimum: 0
          random:
            description: >-
              The sky in "random" mode. A preset sets several parameters at
              once, and any parameter set here overrides the preset's value.
              The same settings always give the same maps.
            type: object
            additionalProperties: false
            properties:
              seed:
                description: Seed for the random sky. Defaults to 0.
                type: integer
                minimum: 0
              preset:
                description: >-
                  Named set of parameters. clear has coverage 0; scattered
                  coverage 0.3, extinction_scale 0.5 and persistence 0.95;
                  overcast coverage 0.9, extinction_scale 1.5 and
                  persistence 0.98; front ramps coverage from 0 to 0.9 over
                  3 hours, and clearing from 0.9 to 0.
                enum: [clear, scattered, overcast, front, clearing]
              coverage:
                description: Fraction of the sky with cloud. Defaults to 0.3.
                type: number
                minimum: 0
                maximum: 1
              coverage_start:
                description: >-
                  Coverage at the start of the night, if it ramps. Defaults
                  to coverage.
                type: number
                minimum: 0
                maximum: 1
              coverage_end:
                description: >-
                  Coverage at the end of the ramp, if it ramps. Defaults to
                  coverage.
                type: number
                minimum: 0
                maximum: 1
              ramp_hours:
                description: >-
                  Hours from the night's first map for coverage to ramp from
                  coverage_start to coverage_end. Defaults to 3.
                type: number
                exclusiveMinimum: 0
              extinction_scale:
                description: >-
                  How thick the clouds get: magnitudes of extinction per unit
                  of the random field above the cloud threshold. Defaults to
                  0.5.
                type: number
                minimum: 0
              spectral_index:
                description: >-
                  Power-law index of the field's angular spectrum; larger
                  makes bigger, smoother clouds. Defaults to 3.5.
                type: number
              wind_speed:
                description: Speed the clouds drift, in deg/hr. Defaults to 10.
                type: number
                minimum: 0
              wind_direction:
                description: >-
                  Where the wind comes from, in degrees east of north.
                  Defaults to 270.
                type: number
              persistence:
                description: >-
                  How much of the cloud pattern survives persistence_time;
                  the rest is replaced by new clouds. Defaults to 0.95.
                type: number
                minimum: 0
                maximum: 1
              persistence_time:
                description: Seconds over which persistence applies. Defaults to 300.
                type: number
                exclusiveMinimum: 0
              moon_radius:
                description: >-
                  Radius around the Moon, when it is up, with no visible
                  tiles, in degrees. Defaults to 30.
                type: number
                minimum: 0
              camera_dropouts:
                description: >-
                  Average number of times a night that a cloud map is
                  missing one camera: the tiles only that camera sees are
                  still visible but have no extinction. Defaults to 2.
                type: number
                minimum: 0
              dropout_fraction:
                description: Fraction of cloud maps never published. Defaults to 0.
                type: number
                minimum: 0
                maximum: 1
              late_fraction:
                description: Fraction of cloud maps published late. Defaults to 0.
                type: number
                minimum: 0
                maximum: 1
              late_seconds:
                description: How late those maps are, in seconds. Defaults to 0.
                type: number
                minimum: 0
              stale_fraction:
                description: >-
                  Fraction of cloud maps whose timestamps are too old.
                  Defaults to 0.
                type: number
                minimum: 0
                maximum: 1
              stale_seconds:
                description: How old those timestamps are, in seconds. Defaults to 0.
                type: number
                minimum: 0
              nan_fraction:
                description: Fraction of cloud maps that are all NaN. Defaults to 0.
                type: number
                minimum: 0
                maximum: 1
    if:
      required: [simulated_data_products]
      properties:
        simulated_data_products:
          const: replay
    then:
      required: [cloudmaps_dir]
      properties:
        cloudmaps_dir:
          minLength: 1
    required:
      - host
      - port
      - connection_timeout
      - read_timeout
      - reconnect_timeout
      - poll_interval
      - ess_index
      - battery_low_threshold
      - s3instance
      - data_product_host
      - data_product_path
      - run_data_product_loop
      - skip_tmpdata_products
      - weather_limits
    additionalProperties: false
    """)
