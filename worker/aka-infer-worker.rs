//! Persistent inference worker. Requests are LE u64 id, LE u32 size, then JPEG.
use akars::camera::CameraFrame;
use akars::tpu::{open_model, InferenceConfig};
use std::io::{self, Read, Write};
use std::time::Instant;

fn main() -> Result<(), Box<dyn std::error::Error>> {
    let path = std::env::args().nth(1).ok_or("model path required")?;
    let mut model = open_model(path)?;
    let config = InferenceConfig {
        classes_num: 1,
        confidence_threshold: 0.8,
        iou_threshold: 0.5,
    };
    let mut input = io::stdin().lock();
    println!("AKADETECT_READY");
    io::stdout().flush()?;
    loop {
        let mut header = [0u8; 12];
        if let Err(error) = input.read_exact(&mut header) {
            if error.kind() == io::ErrorKind::UnexpectedEof {
                return Ok(());
            }
            return Err(error.into());
        }
        let id = u64::from_le_bytes(header[..8].try_into()?);
        let size = u32::from_le_bytes(header[8..].try_into()?) as usize;
        if !(4..=2 * 1024 * 1024).contains(&size) {
            return Err("invalid JPEG size".into());
        }
        let mut jpeg = vec![0; size];
        input.read_exact(&mut jpeg)?;
        if !jpeg.starts_with(&[255, 216]) || !jpeg.ends_with(&[255, 217]) {
            return Err("incomplete JPEG".into());
        }
        let start = Instant::now();
        let detections = model.infer(
            &CameraFrame {
                jpeg,
                width: 640,
                height: 480,
            },
            config,
        )?;
        let boxes: Vec<String> = detections
            .iter()
            .filter_map(|d| {
                let values = [d.score, d.bbox.x, d.bbox.y, d.bbox.w, d.bbox.h];
                values.iter().all(|v| v.is_finite()).then(|| {
                    format!(
                        "{{\"class\":{},\"score\":{},\"cx\":{},\"cy\":{},\"w\":{},\"h\":{}}}",
                        d.cls, d.score, d.bbox.x, d.bbox.y, d.bbox.w, d.bbox.h
                    )
                })
            })
            .collect();
        println!(
            "AKADETECT {{\"frame_id\":{id},\"ms\":{},\"boxes\":[{}]}}",
            start.elapsed().as_millis(),
            boxes.join(",")
        );
        io::stdout().flush()?;
    }
}
