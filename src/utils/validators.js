/**
 * Client-side form and production constraint validators.
 */

export function isValidEmail(email) {
  if (!email || typeof email !== 'string') return false;
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim());
}

export function validateLoginForm({ email, password }) {
  const errors = {};
  if (!email || !email.trim()) {
    errors.email = 'Enter your work email address.';
  } else if (!isValidEmail(email)) {
    errors.email = 'Enter a valid email address format (for example, name@company.com).';
  }

  if (!password) {
    errors.password = 'Enter your password.';
  } else if (password.length > 72) {
    errors.password = 'Password must not exceed 72 characters.';
  }

  return errors;
}

export function validateRegisterForm({ fullName, email, password, organizationName }) {
  const errors = {};
  if (!fullName || !fullName.trim()) {
    errors.fullName = 'Enter your full name.';
  } else if (fullName.trim().length > 160) {
    errors.fullName = 'Full name must be 160 characters or fewer.';
  }

  if (!email || !email.trim()) {
    errors.email = 'Enter your work email address.';
  } else if (!isValidEmail(email)) {
    errors.email = 'Enter a valid email address format (for example, name@company.com).';
  }

  if (!password) {
    errors.password = 'Create a password.';
  } else if (password.length < 8) {
    errors.password = 'Password must be at least 8 characters long.';
  } else if (password.length > 72) {
    errors.password = 'Password must not exceed 72 characters.';
  }

  if (organizationName && organizationName.trim().length > 0 && organizationName.trim().length < 2) {
    errors.organizationName = 'Organization name must be at least 2 characters.';
  }

  return errors;
}

export function validateProductionPlan(form) {
  const errors = {};

  if (!form.orderName || !form.orderName.trim()) {
    errors.orderName = 'Production order name is required.';
  }

  const quantity = Number(form.requiredQuantity);
  if (form.requiredQuantity === '' || form.requiredQuantity === null || form.requiredQuantity === undefined || !Number.isFinite(quantity) || quantity <= 0) {
    errors.requiredQuantity = 'Enter a production quantity greater than 0.';
  }

  const duration = Number(form.productionDuration);
  if (form.productionDuration === '' || form.productionDuration === null || form.productionDuration === undefined || !Number.isFinite(duration) || duration <= 0) {
    errors.productionDuration = 'Enter a production duration in hours greater than 0.';
  }

  if (!form.startDate) {
    errors.startDate = 'Select a production start date.';
  }

  if (!form.deadline) {
    errors.deadline = 'Select a production deadline.';
  } else if (form.startDate && form.deadline < form.startDate) {
    errors.deadline = 'Deadline must be on or after the start date.';
  }

  const capacity = Number(form.availableCapacity);
  if (form.availableCapacity === '' || form.availableCapacity === null || form.availableCapacity === undefined || !Number.isFinite(capacity) || capacity <= 0) {
    errors.availableCapacity = 'Enter available capacity (units/hour) greater than 0.';
  }

  const opHoursDay = Number(form.operatingHoursPerDay);
  if (form.operatingHoursPerDay === '' || form.operatingHoursPerDay === null || form.operatingHoursPerDay === undefined || !Number.isFinite(opHoursDay) || opHoursDay <= 0 || opHoursDay > 24) {
    errors.operatingHoursPerDay = 'Enter available operating hours per day between 1 and 24.';
  }

  if (!form.shifts || form.shifts.length === 0) {
    errors.shifts = 'Select at least one available production shift.';
  }

  const hasValue = (val) => val !== undefined && val !== null && val !== '';

  if (hasValue(form.energyPerUnit)) {
    const epu = Number(form.energyPerUnit);
    if (!Number.isFinite(epu) || epu < 0) {
      errors.energyPerUnit = 'Energy per unit must be zero or positive.';
    }
  }

  if (hasValue(form.maxEnergyDemand)) {
    const maxD = Number(form.maxEnergyDemand);
    if (!Number.isFinite(maxD) || maxD <= 0) {
      errors.maxEnergyDemand = 'Maximum demand constraint must be greater than 0.';
    }
  }

  if (hasValue(form.tariffRate)) {
    const tariff = Number(form.tariffRate);
    if (!Number.isFinite(tariff) || tariff < 0) {
      errors.tariffRate = 'Electricity tariff must be zero or positive.';
    }
  }

  if (hasValue(form.maintenanceDuration)) {
    const md = Number(form.maintenanceDuration);
    if (!Number.isFinite(md) || md < 0) {
      errors.maintenanceDuration = 'Maintenance duration must be zero or positive.';
    } else if (md > 0 && !form.maintenanceStart) {
      errors.maintenanceStart = 'Select a maintenance start date and time when duration is greater than 0.';
    }
  }

  if (hasValue(form.outageDuration)) {
    const od = Number(form.outageDuration);
    if (!Number.isFinite(od) || od < 0) {
      errors.outageDuration = 'Outage duration must be zero or positive.';
    } else if (od > 0 && !form.outageStart) {
      errors.outageStart = 'Select a grid outage start date and time when duration is greater than 0.';
    }
  }

  if (form.backupAvailable) {
    if (hasValue(form.backupCapacityKw)) {
      const bc = Number(form.backupCapacityKw);
      if (!Number.isFinite(bc) || bc <= 0) {
        errors.backupCapacityKw = 'Backup capacity must be greater than 0 kW.';
      }
    }
    if (hasValue(form.backupCostPerKwh)) {
      const br = Number(form.backupCostPerKwh);
      if (!Number.isFinite(br) || br < 0) {
        errors.backupCostPerKwh = 'Backup energy cost must be zero or positive.';
      }
    }
  }

  if (form.useTouTariff) {
    ['touOffPeakRate', 'touMidPeakRate', 'touPeakRate'].forEach((key) => {
      if (hasValue(form[key])) {
        const rate = Number(form[key]);
        if (!Number.isFinite(rate) || rate < 0) {
          errors[key] = 'Rate must be zero or positive.';
        }
      }
    });

    const peakStart = Number(form.touPeakStart);
    const peakEnd = Number(form.touPeakEnd);
    const startValid =
      hasValue(form.touPeakStart) && Number.isInteger(peakStart) && peakStart >= 0 && peakStart <= 23;
    const endValid =
      hasValue(form.touPeakEnd) && Number.isInteger(peakEnd) && peakEnd >= 0 && peakEnd <= 23;

    if (!startValid) {
      errors.touPeakStart = 'On-Peak Start Hour must be a whole hour from 0 to 23.';
    }
    if (!endValid) {
      errors.touPeakEnd = 'On-Peak End Hour must be a whole hour from 0 to 23.';
    } else if (startValid && peakEnd <= peakStart) {
      errors.touPeakEnd = 'On-Peak End Hour must be greater than On-Peak Start Hour (0–23).';
    }
  }

  return errors;
}
