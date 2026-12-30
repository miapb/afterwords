use crate::RATE;

pub const HEADER: u64 = 44;
const SAMPLE_BYTES: u64 = 2;

/// Where the sound ends in a file with this many samples.
pub fn file_len(samples: u64) -> u64 {
    HEADER + samples * SAMPLE_BYTES
}

/// Whole samples in a file of this length.
pub fn samples_in(file_len: u64) -> u64 {
    file_len.saturating_sub(HEADER) / SAMPLE_BYTES
}

/// The header of a plain WAV file. A recording ends long before its size needs more than 32 bits.
pub fn header(samples: u64) -> [u8; HEADER as usize] {
    let data = u32::try_from(samples * SAMPLE_BYTES).unwrap_or(u32::MAX - 36);
    let rate = RATE as u32;
    let mut out = [0; HEADER as usize];
    out[0..4].copy_from_slice(b"RIFF");
    out[4..8].copy_from_slice(&(data + 36).to_le_bytes());
    out[8..16].copy_from_slice(b"WAVEfmt ");
    out[16..20].copy_from_slice(&16u32.to_le_bytes());
    out[20..22].copy_from_slice(&1u16.to_le_bytes()); // plain samples
    out[22..24].copy_from_slice(&1u16.to_le_bytes()); // one channel
    out[24..28].copy_from_slice(&rate.to_le_bytes());
    out[28..32].copy_from_slice(&(rate * SAMPLE_BYTES as u32).to_le_bytes());
    out[32..34].copy_from_slice(&(SAMPLE_BYTES as u16).to_le_bytes());
    out[34..36].copy_from_slice(&16u16.to_le_bytes());
    out[36..40].copy_from_slice(b"data");
    out[40..44].copy_from_slice(&data.to_le_bytes());
    out
}
